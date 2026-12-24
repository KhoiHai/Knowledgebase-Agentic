"""
DOCX -> ParsedDocument (same document.json as PDF). Reads the OOXML parts directly (zipfile + ElementTree).

Body walk in document order (paragraphs and tables interleaved, content controls opened):
- heading      outline level of the paragraph or its style chain ("Heading 1".., "Title"); when the file uses
               no heading style at all: short bold / large paragraphs, levelled like PDF (size + numbering)
- list_item    paragraph with numbering; the number Word would show ("1.", "a)", "Điều 3.") is computed from
               numbering.xml and put in front of the text (bullets are not)
- table        grid from gridSpan / vMerge; "repeat header row" gives the header count; a table whose rows
               all have one cell is a layout box: its paragraphs are read as body text
- caption      "Bảng 3: ..." paragraph (Caption style or numbered title) right above / below a table
- skipped      table of contents, deleted text (track changes), field codes, headers / footers, comments
- floats       footnotes / endnotes ("[^3] ..."), text boxes
Pages: Word's last rendered page breaks when the file has them, otherwise explicit page / section breaks.
"""
from __future__ import annotations

import hashlib
import re
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

from ..models import Block, Page, ParsedDocument
from ..structure.headings import heading_levels
from .common import build_sections, clean_grid

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
EP = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"


def w(tag: str) -> str:
    return f"{{{W}}}{tag}"


def _val(el, tag: str, attr: str = "val") -> str | None:
    """Attribute w:<attr> of child w:<tag>, "" if the child has no such attribute, None if no child."""
    if el is None:
        return None
    c = el.find(w(tag))
    return None if c is None else c.get(w(attr), "")


def _on(el, tag: str) -> bool | None:
    """Toggle property (<w:b/>, <w:b w:val="0"/>): True / False / None (not set)."""
    v = _val(el, tag)
    return None if v is None else v.lower() not in ("0", "false", "off")


_CAPTION_RX = re.compile(r"^(Bảng|Table|Biểu)\s*\d", re.I)
_TERMINAL = (".", ";", ",", "!", "?", ":")
_WRAP = {w(t) for t in ("hyperlink", "smartTag", "ins", "moveTo", "fldSimple", "customXml", "sdtContent", "dir", "bdo")}
_SKIP = {w(t) for t in ("del", "moveFrom", "pPr", "rPr", "instrText", "delText", "delInstrText", "commentReference",
                        "proofErr", "bookmarkStart", "bookmarkEnd")}


# ----------------------------------------------------------------------------------------------- package
class _Package:
    def __init__(self, path: Path):
        self.zip = zipfile.ZipFile(path)
        self.names = set(self.zip.namelist())
        main = self._target("_rels/.rels", "/officeDocument") or "word/document.xml"
        self.main = main
        base = PurePosixPath(main).parent
        rels = f"{base}/_rels/{PurePosixPath(main).name}.rels"
        self.parts = {}
        for kind in ("styles", "numbering", "footnotes", "endnotes"):
            t = self._target(rels, "/" + kind, base)
            if t:
                self.parts[kind] = t

    def _target(self, rels: str, suffix: str, base: PurePosixPath | None = None) -> str | None:
        if rels not in self.names:
            return None
        for r in ET.fromstring(self.zip.read(rels)).iter(f"{{{PKG_REL}}}Relationship"):
            if r.get("Type", "").endswith(suffix) and r.get("TargetMode") != "External":
                t = r.get("Target", "").lstrip("/")
                return str(base / t) if base is not None and not r.get("Target", "").startswith("/") else t
        return None

    def xml(self, name: str | None):
        if not name or name not in self.names:
            return None
        return ET.fromstring(self.zip.read(name))

    def raw(self, name: str) -> bytes:
        return self.zip.read(name)

    def app_pages(self) -> int | None:
        x = self.xml("docProps/app.xml")
        p = x.find(f"{{{EP}}}Pages") if x is not None else None
        return int(p.text) if p is not None and (p.text or "").isdigit() else None


# ------------------------------------------------------------------------------------------------ styles
class _Styles:
    def __init__(self, root):
        self.by_id: dict[str, ET.Element] = {}
        self.default_para: str | None = None
        self.default_size = 22.0                      # half-points (11 pt)
        if root is None:
            return
        dd = root.find(f"{w('docDefaults')}/{w('rPrDefault')}/{w('rPr')}")
        sz = _val(dd, "sz")
        if sz and sz.isdigit():
            self.default_size = float(sz)
        for s in root.iter(w("style")):
            sid = s.get(w("styleId"))
            if not sid:
                continue
            self.by_id[sid] = s
            if s.get(w("type")) == "paragraph" and s.get(w("default")) in ("1", "true"):
                self.default_para = sid

    def chain(self, sid: str | None) -> list[ET.Element]:
        out, seen = [], set()
        sid = sid or self.default_para
        while sid and sid in self.by_id and sid not in seen:
            seen.add(sid)
            s = self.by_id[sid]
            out.append(s)
            sid = _val(s, "basedOn")
        return out

    def name(self, sid: str | None) -> str:
        s = self.by_id.get(sid or self.default_para or "")
        n = _val(s, "name") if s is not None else None
        return (n or sid or "").lower()

    def ppr(self, sid: str | None, tag: str):
        """First w:pPr/<tag> found up the style chain."""
        for s in self.chain(sid):
            c = s.find(f"{w('pPr')}/{w(tag)}")
            if c is not None:
                return c
        return None

    def rpr(self, sid: str | None, tag: str):
        for s in self.chain(sid):
            c = s.find(f"{w('rPr')}/{w(tag)}")
            if c is not None:
                return c
        return None


def _toggle(el) -> bool | None:
    return None if el is None else el.get(w("val"), "1").lower() not in ("0", "false", "off")


# --------------------------------------------------------------------------------------------- numbering
_ROMAN = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
          (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]


def _roman(n: int) -> str:
    out = ""
    for v, s in _ROMAN:
        while n >= v:
            out, n = out + s, n - v
    return out


def _letter(n: int) -> str:                         # 1 -> a, 26 -> z, 27 -> aa (Word repeats the letter)
    return chr(ord("a") + (n - 1) % 26) * ((n - 1) // 26 + 1)


def _fmt_num(n: int, fmt: str) -> str:
    if fmt == "lowerLetter":
        return _letter(n)
    if fmt == "upperLetter":
        return _letter(n).upper()
    if fmt == "lowerRoman":
        return _roman(n)
    if fmt == "upperRoman":
        return _roman(n).upper()
    if fmt == "decimalZero":
        return f"{n:02d}"
    if fmt == "none":
        return ""
    return str(n)                                   # decimal and anything exotic


class _Numbering:
    """Computes the label Word shows for a numbered paragraph. Counters are kept per abstract list, so lists
    sharing one definition continue each other unless a w:num restarts them (startOverride)."""

    def __init__(self, root, styles: _Styles):
        self.abstract: dict[str, dict[int, dict]] = {}
        self.nums: dict[str, tuple[str, dict[int, int]]] = {}
        self.counters: dict[str, list[int | None]] = {}
        self.started: set[str] = set()
        if root is None:
            return
        links: dict[str, str] = {}
        for a in root.iter(w("abstractNum")):
            aid = a.get(w("abstractNumId"))
            self.abstract[aid] = {int(l.get(w("ilvl"), "0")): self._lvl(l) for l in a.iter(w("lvl"))}
            link = _val(a, "numStyleLink")
            if link:
                links[aid] = link
        for n in root.iter(w("num")):
            nid = n.get(w("numId"))
            aid = _val(n, "abstractNumId")
            overrides = {}
            for o in n.iter(w("lvlOverride")):
                start = _val(o, "startOverride")
                if start and start.lstrip("-").isdigit():
                    overrides[int(o.get(w("ilvl"), "0"))] = int(start)
            self.nums[nid] = (aid, overrides)
        # numStyleLink: the abstract list only points at a style whose numPr holds the real list
        for aid, style in links.items():
            num = styles.ppr(style, "numPr")
            nid = _val(num, "numId") if num is not None else None
            if nid in self.nums and self.nums[nid][0] != aid:
                self.abstract[aid] = self.abstract.get(self.nums[nid][0], {})

    @staticmethod
    def _lvl(l) -> dict:
        start = _val(l, "start")
        return {"start": int(start) if start and start.lstrip("-").isdigit() else 1,
                "fmt": _val(l, "numFmt") or "decimal", "text": _val(l, "lvlText") or "",
                "legal": _on(l, "isLgl") or False}

    def label(self, num_id: str, ilvl: int) -> tuple[str, bool] | None:
        """(label, is_bullet), advancing the counters; None when the paragraph is not numbered."""
        if num_id in (None, "0") or num_id not in self.nums:
            return None
        aid, overrides = self.nums[num_id]
        levels = self.abstract.get(aid)
        if not levels:
            return None
        ilvl = max(0, min(ilvl, 8))
        lvl = levels.get(ilvl) or {"start": 1, "fmt": "decimal", "text": f"%{ilvl + 1}.", "legal": False}
        cnt = self.counters.setdefault(aid, [None] * 9)
        if num_id not in self.started:
            self.started.add(num_id)
            for k, start in overrides.items():
                if 0 <= k < 9:
                    cnt[k] = start - 1
        if lvl["fmt"] == "bullet":
            return "", True
        cnt[ilvl] = lvl["start"] if cnt[ilvl] is None else cnt[ilvl] + 1
        for k in range(ilvl + 1, 9):
            cnt[k] = None

        def sub(m):
            k = int(m.group(1)) - 1
            if not 0 <= k < 9:
                return ""
            other = levels.get(k, {"start": 1, "fmt": "decimal"})
            v = cnt[k] if cnt[k] is not None else other["start"]
            return _fmt_num(v, "decimal" if lvl["legal"] else (lvl["fmt"] if k == ilvl else other["fmt"]))
        return re.sub(r"%(\d)", sub, lvl["text"]).strip(), False


# ------------------------------------------------------------------------------------------------ parser
class _Parser:
    def __init__(self, pkg: _Package):
        self.pkg = pkg
        self.styles = _Styles(pkg.xml(pkg.parts.get("styles")))
        self.numbering = _Numbering(pkg.xml(pkg.parts.get("numbering")), self.styles)
        self.rendered_breaks = b"lastRenderedPageBreak" in pkg.raw(pkg.main)
        self.page = 1
        self.blocks: list[Block] = []        # body, in order
        self.floats: list[Block] = []
        self.note_pages: dict[tuple[str, str], int] = {}
        self.n_para = 0
        self.n_table = 0
        self.n_box = 0

    # -- text of one paragraph ------------------------------------------------------------------------
    def _para_text(self, p) -> tuple[str, dict]:
        """Text plus run statistics: chars in bold, chars per font size, page at the first character."""
        sid = _val(p.find(w("pPr")), "pStyle")
        style_bold = _toggle(self.styles.rpr(sid, "b"))
        style_sz = self.styles.rpr(sid, "sz")
        style_size = float(style_sz.get(w("val"))) if style_sz is not None and (style_sz.get(w("val")) or "").isdigit() \
            else self.styles.default_size
        st = {"bold": 0, "chars": 0, "sizes": {}, "page": None}
        out: list[str] = []

        def brk():                                  # the page of the paragraph is the page of its first character
            self.page += 1

        def run(r):
            rpr = r.find(w("rPr"))
            rs = _val(rpr, "rStyle")
            b = _on(rpr, "b")
            if b is None:
                b = _toggle(self.styles.rpr(rs, "b")) if rs else None
            if b is None:
                b = bool(style_bold)
            sz = _val(rpr, "sz")
            size = float(sz) if sz and sz.isdigit() else style_size
            vanish = _on(rpr, "vanish")
            for c in r:
                tag = c.tag
                if tag == w("t") and not vanish:
                    piece = c.text or ""
                elif tag == w("tab"):
                    piece = "\t"
                elif tag in (w("br"), w("cr")):
                    if c.get(w("type")) == "page":
                        if not self.rendered_breaks:
                            brk()
                        piece = ""
                    else:
                        piece = "\n"
                elif tag == w("lastRenderedPageBreak"):
                    if self.rendered_breaks:
                        brk()
                    piece = ""
                elif tag == w("noBreakHyphen"):
                    piece = "-"
                elif tag in (w("footnoteReference"), w("endnoteReference")):
                    kind = "fn" if tag == w("footnoteReference") else "en"
                    nid = c.get(w("id"), "")
                    self.note_pages[(kind, nid)] = self.page
                    piece = f"[^{'' if kind == 'fn' else 'e'}{nid}]"
                elif tag in (w("drawing"), w("pict"), f"{{{MC}}}AlternateContent", w("object")):
                    self._text_boxes(c)
                    piece = ""
                else:
                    piece = ""
                if piece:
                    if st["page"] is None and piece.strip():
                        st["page"] = self.page
                    out.append(piece)
                    n = len(piece.strip())
                    st["chars"] += n
                    st["bold"] += n if b else 0
                    st["sizes"][size] = st["sizes"].get(size, 0) + n

        def walk(el):
            for c in el:
                tag = c.tag
                if tag == w("r"):
                    run(c)
                elif tag in _SKIP:
                    continue
                elif tag in _WRAP or tag == w("sdt"):
                    walk(c)
                elif tag in (f"{{{M}}}oMath", f"{{{M}}}oMathPara"):
                    t = "".join(x.text or "" for x in c.iter(f"{{{M}}}t"))
                    if t:
                        out.append(t)
                        st["chars"] += len(t)
                elif tag == f"{{{MC}}}AlternateContent":
                    self._text_boxes(c)
        walk(p)
        text = "".join(out)
        text = re.sub(r"[ \t ]+", " ", text)
        text = "\n".join(line.strip() for line in text.split("\n")).strip()
        if st["page"] is None:
            st["page"] = self.page
        return text, st

    def _text_boxes(self, el) -> None:
        """Text boxes inside a drawing become floats. In mc:AlternateContent only the first choice is read
        (the VML fallback repeats the same text)."""
        if el.tag == f"{{{MC}}}AlternateContent":
            choice = el.find(f"{{{MC}}}Choice")
            el = choice if choice is not None else el
        for box in el.iter(w("txbxContent")):
            texts = []
            for p in box.iter(w("p")):
                t, _ = self._para_text_plain(p)
                if t:
                    texts.append(t)
            if texts:
                self.n_box += 1
                self.floats.append(Block(id=f"x{self.n_box}", page=self.page, order=-1, type="other", role="float",
                                         text="\n".join(texts), bbox=None, reason="textbox", loc=f"box{self.n_box}"))

    def _para_text_plain(self, p) -> tuple[str, None]:
        """Text of a paragraph inside a text box / note: no page counting, no nested boxes."""
        parts = []
        for el in p.iter():
            if el.tag == w("t"):
                parts.append(el.text or "")
            elif el.tag == w("tab"):
                parts.append(" ")
        return re.sub(r"\s+", " ", "".join(parts)).strip(), None

    # -- paragraph classification -------------------------------------------------------------------
    def _paragraph(self, p, in_table: bool = False) -> Block | None:
        ppr = p.find(w("pPr"))
        sid = _val(ppr, "pStyle")
        sname = self.styles.name(sid)
        if not self.rendered_breaks and _on(ppr, "pageBreakBefore"):
            self.page += 1
        if sname.startswith("toc") or sname.startswith("table of figures"):
            return None
        text, st = self._para_text(p)
        if not self.rendered_breaks and ppr is not None and ppr.find(w("sectPr")) is not None:
            t = _val(ppr.find(w("sectPr")), "type")
            if t in (None, "nextPage", "oddPage", "evenPage"):
                self.page += 1                      # the next section starts on a new page

        # numbering (direct, else from the style); a heading style may carry its own numbering
        num = ppr.find(w("numPr")) if ppr is not None else None
        if num is None:
            num = self.styles.ppr(sid, "numPr")
        label = None
        if num is not None:
            nid = _val(num, "numId")
            il = _val(num, "ilvl")
            if il is None:
                sil = self.styles.ppr(sid, "numPr")
                il = _val(sil, "ilvl") if sil is not None else None
            label = self.numbering.label(nid, int(il) if il and il.isdigit() else 0)
        if not text:
            return None
        self.n_para += 1
        if label and label[0]:
            text = f"{label[0]} {text}"

        outline = _val(ppr, "outlineLvl")
        if outline is None:
            o = self.styles.ppr(sid, "outlineLvl")
            outline = o.get(w("val")) if o is not None else None
        level = None
        if outline is not None and outline.isdigit() and int(outline) < 9:
            level = int(outline) + 1
        else:
            m = re.match(r"^heading\s*(\d)$", sname)
            if m:
                level = int(m.group(1))
            elif sname in ("title",):
                level = 0                          # above Heading 1; levels are compacted later
        size = max(st["sizes"], key=st["sizes"].get) / 2 if st["sizes"] else self.styles.default_size / 2
        kind = "heading" if level is not None and not in_table and len(text) <= 300 else (
            "list_item" if label else "paragraph")
        b = Block(id=f"b{len(self.blocks)}", page=st["page"], order=len(self.blocks), type=kind, role="body",
                  text=text, bbox=None, heading_level=level if kind == "heading" else None, loc=f"p{self.n_para}")
        b.__dict__.update(_size=size, _bold=st["chars"] > 0 and st["bold"] >= 0.9 * st["chars"],
                          _bullet=bool(label and label[1]), _style=sname)
        return b

    # -- tables -------------------------------------------------------------------------------------
    @staticmethod
    def _children(el, tag: str):
        """Direct children <tag>, looking through content controls / custom XML wrappers."""
        for c in el:
            if c.tag == w(tag):
                yield c
            elif c.tag in (w("sdt"), w("sdtContent"), w("customXml")):
                yield from _Parser._children(c, tag)

    def _table(self, tbl) -> list[Block]:
        trs = list(self._children(tbl, "tr"))
        cells_per_row = [len(list(self._children(tr, "tc"))) for tr in trs]
        if not trs or max(cells_per_row) <= 1:          # layout box: read its paragraphs as body text
            out = []
            for tr in trs:
                for tc in self._children(tr, "tc"):
                    out += self._body(tc)
            return out

        self.n_table += 1
        page = self.page
        rows: list[list[str]] = []
        spans: list[list[tuple[int, int]]] = []
        vmerge: list[tuple[int, int]] = []
        header = 0
        header_open = True
        first_bold = True
        for ri, tr in enumerate(trs):
            trpr = tr.find(w("trPr"))
            if header_open and _on(trpr, "tblHeader"):
                header += 1
            else:
                header_open = False
            col = int(_val(trpr, "gridBefore") or 0) if (_val(trpr, "gridBefore") or "0").isdigit() else 0
            row = [""] * col
            groups = [(j, j) for j in range(col)]
            for tc in self._children(tr, "tc"):
                tcpr = tc.find(w("tcPr"))
                gs = _val(tcpr, "gridSpan")
                span = int(gs) if gs and gs.isdigit() and int(gs) > 0 else 1
                vm = _val(tcpr, "vMerge")
                texts, bold = [], []
                for el in tc:
                    if el.tag == w("p") or el.tag == w("sdt"):
                        for p in ([el] if el.tag == w("p") else el.iter(w("p"))):
                            t, st = self._para_text(p)
                            ppr = p.find(w("pPr"))
                            num = ppr.find(w("numPr")) if ppr is not None else None
                            lab = self.numbering.label(_val(num, "numId"), int(_val(num, "ilvl") or 0)) \
                                if num is not None else None
                            if t:
                                texts.append(f"{lab[0]} {t}" if lab and lab[0] else t)
                                bold.append(st["chars"] > 0 and st["bold"] >= 0.9 * st["chars"])
                    elif el.tag == w("tbl"):                  # nested table: one line per row
                        texts += self._nested_text(el)
                text = "\n".join(texts)
                if vm is not None and vm != "restart":       # continues the merge from the row above
                    text = ""
                    vmerge += [(ri, j) for j in range(len(row), len(row) + span)]
                if ri == 0 and texts and not all(bold):
                    first_bold = False
                groups.append((len(row), len(row) + span - 1))
                row += [text] + [""] * (span - 1)
            rows.append(row)
            spans.append(groups)
        rows, spans, vmerge = clean_grid(rows, spans, vmerge)
        if not rows:
            return []
        b = Block(id=f"b{len(self.blocks)}", page=page, order=len(self.blocks), type="table", role="body",
                  text="", bbox=None, rows=rows, loc=f"t{self.n_table}")
        b.__dict__.update(_spans=spans, _vmerge=vmerge, _first_bold=first_bold,
                          _header_hint=header if 0 < header < len(rows) else None)
        return [b]

    def _nested_text(self, tbl) -> list[str]:
        out = []
        for tr in self._children(tbl, "tr"):
            cells = []
            for tc in self._children(tr, "tc"):
                cells.append(" ".join(t for t, _ in (self._para_text_plain(p) for p in tc.iter(w("p"))) if t))
            if any(cells):
                out.append(" | ".join(cells))
        return out

    # -- body -----------------------------------------------------------------------------------------
    def _body(self, container, in_table: bool = False) -> list[Block]:
        out: list[Block] = []
        for el in container:
            tag = el.tag
            if tag == w("p"):
                b = self._paragraph(el, in_table)
                if b is not None:
                    out.append(b)
            elif tag == w("tbl"):
                out += self._table(el)
            elif tag == w("sdt"):
                gallery = el.find(f"{w('sdtPr')}/{w('docPartObj')}/{w('docPartGallery')}")
                if gallery is not None and "table of contents" in (gallery.get(w("val")) or "").lower():
                    continue                                  # TOC: repeats the headings
                content = el.find(w("sdtContent"))
                if content is not None:
                    out += self._body(content, in_table)
            elif tag in (w("customXml"), f"{{{MC}}}AlternateContent"):
                out += self._body(el, in_table)
        return out

    def _notes(self, kind: str) -> None:
        root = self.pkg.xml(self.pkg.parts.get("footnotes" if kind == "fn" else "endnotes"))
        if root is None:
            return
        tag = "footnote" if kind == "fn" else "endnote"
        for n in root.iter(w(tag)):
            nid = n.get(w("id"), "")
            if n.get(w("type")) in ("separator", "continuationSeparator", "continuationNotice"):
                continue
            text = " ".join(t for t, _ in (self._para_text_plain(p) for p in n.iter(w("p"))) if t)
            if not text:
                continue
            mark = f"[^{'' if kind == 'fn' else 'e'}{nid}]"
            self.floats.append(Block(id=f"{kind}{nid}", page=self.note_pages.get((kind, nid), 1), order=-1,
                                     type="footnote", role="float", text=f"{mark} {text}", bbox=None,
                                     reason="footnote" if kind == "fn" else "endnote", loc=f"{kind}{nid}"))

    def run(self, progress: Callable[[float], None]) -> tuple[list[Block], int]:
        root = self.pkg.xml(self.pkg.main)
        body = root.find(w("body")) if root is not None else None
        if body is None:
            return [], 1
        children = list(body)
        blocks: list[Block] = []
        step = max(1, len(children) // 20)
        for i, el in enumerate(children):
            blocks += self._body([el])
            if i % step == 0:
                progress(0.9 * i / len(children))
        self._notes("fn")
        self._notes("en")
        for i, b in enumerate(blocks):
            b.order = i
            b.id = f"p{b.page}-b{i}"
        self.blocks = blocks
        return blocks, self.page


# ----------------------------------------------------------------------------------------- post steps
def _attach_captions(blocks: list[Block]) -> list[Block]:
    """A "Bảng 3: ..." paragraph right above (or below) a table becomes its caption."""
    drop = set()
    for i, b in enumerate(blocks):
        if b.type != "table":
            continue
        for j in (i - 1, i + 1):
            if 0 <= j < len(blocks) and j not in drop:
                c = blocks[j]
                if c.type in ("paragraph", "heading") and len(c.text) < 300 and (
                        _CAPTION_RX.match(c.text) or (c.__dict__.get("_style") == "caption" and j == i - 1)):
                    b.__dict__["_caption"] = c.text.replace("\n", " ")
                    drop.add(j)
                    break
    return [b for i, b in enumerate(blocks) if i not in drop]


def _levels(blocks: list[Block]) -> None:
    """Styled headings: compact the outline levels used (Title=0, Heading 1=1...) to 1, 2, 3...
    No heading style in the file: promote short bold / large paragraphs and level them like PDF headings."""
    styled = [b for b in blocks if b.type == "heading"]
    if styled:
        used = sorted({b.heading_level for b in styled})
        rank = {lv: i + 1 for i, lv in enumerate(used)}
        for b in styled:
            b.heading_level = min(rank[b.heading_level], 6)
        return
    sizes: dict[float, int] = {}
    for b in blocks:
        if b.type in ("paragraph", "list_item"):
            sizes[b._size] = sizes.get(b._size, 0) + len(b.text)
    if not sizes:
        return
    body = max(sizes, key=sizes.get)
    cands = []
    for b in blocks:
        if b.type not in ("paragraph", "list_item") or b._bullet or "\n" in b.text:
            continue
        t = b.text.strip()
        if not 2 <= len(t) <= 150 or t.endswith(_TERMINAL) or _CAPTION_RX.match(t):
            continue
        if b._bold or b._size >= body + 1.5:
            cands.append(b)
    # a document that is bold everywhere has no "bold heading" signal
    if not cands or len(cands) > 0.5 * sum(1 for b in blocks if b.type in ("paragraph", "list_item")):
        return
    for b in cands:
        b.type = "heading"
    levels = heading_levels(blocks)
    for b in cands:
        b.heading_level = levels.get(b.id, 1)


def parse(path: str | Path, file_name: str | None = None,
          progress: Callable[[float], None] | None = None) -> ParsedDocument:
    path = Path(path)
    report = progress or (lambda _: None)
    report(0.0)
    with zipfile.ZipFile(path):                     # clear error for a damaged / non-zip file
        pass
    pkg = _Package(path)
    try:
        parser = _Parser(pkg)
        blocks, counted = parser.run(report)
        app_pages = pkg.app_pages()
    finally:
        pkg.zip.close()
    blocks = _attach_captions(blocks)
    _levels(blocks)
    page_count = max(counted, max((b.page for b in blocks), default=1))
    if parser.rendered_breaks:                      # Word's own count is exact when it last saved the file
        page_count = max(page_count, app_pages or 0)
    pages = [Page(number=i, kind="digital") for i in range(1, page_count + 1)]
    for f in parser.floats:
        f.page = min(f.page, page_count)
        pages[f.page - 1].blocks.append(f)
    for b in blocks:
        pages[b.page - 1].blocks.append(b)
    sections = build_sections(blocks)
    report(1.0)
    return ParsedDocument(file=file_name or path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          pages=pages, sections=sections, format="docx")
