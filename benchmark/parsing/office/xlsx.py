"""
XLSX -> ParsedDocument (same document.json as PDF). One section per visible sheet (heading = sheet name);
the sheet's "pages" entry is {number, kind: "sheet", name}.

Per sheet:
1. cells    value as Excel shows it (cached formula result, number format: %, decimals, dates); a formula
            without a cached result (file written by a script, never opened in Excel) keeps "=FORMULA".
            Hidden rows / columns and hidden sheets are skipped.
2. regions  connected groups of non-empty cells (8-neighbour, merged cells count as filled). A blank row or
            column separates two tables.
3. each region
   - title rows on top (one value, the row below has several) -> caption of the table
   - note rows at the bottom (one value in the first column: "Ghi chú", "Nguồn"...) -> paragraphs after it
   - one column of long text, or a single cell -> paragraphs
   - otherwise a table: header = leading bold / filled rows without data numbers, else the PDF heuristic;
     merged header cells give the column groups, merged body cells are copied down
A title alone above a region (blank row in between) also becomes its caption.
loc: "Sheet1!B3:F20" for tables, "Sheet1!A1" for paragraphs.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import zipfile
from collections.abc import Callable
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter

from ..models import Block, Page, ParsedDocument
from ..tables.headers import is_data_number
from .common import build_sections, clean_grid

_NOTE_RX = re.compile(r"^(\*|-|•|Ghi chú|Chú thích|Lưu ý|Nguồn|Note|Notes|Source)\b", re.I)
_WHITE = {"00000000", "FFFFFFFF", "00FFFFFF"}


def _decimals(fmt: str) -> int | None:
    """Decimal places of a number format ("#,##0.00" -> 2, "0%" -> 0), None for General / text."""
    if not fmt or fmt == "General" or fmt == "@":
        return None
    first = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", fmt.split(";")[0])
    m = re.search(r"[0#?]\.([0#?]+)", first)
    if m:
        return len(m.group(1))
    return 0 if re.search(r"[0#?]", first) else None


def cell_text(v, fmt: str = "General") -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, dt.datetime):
        if v.time() == dt.time(0):
            return v.date().isoformat()
        return v.strftime("%Y-%m-%d %H:%M" if v.second == 0 else "%Y-%m-%d %H:%M:%S")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):
        return v.strftime("%H:%M" if v.second == 0 else "%H:%M:%S")
    if isinstance(v, dt.timedelta):
        return str(v)
    if isinstance(v, (int, float)):
        d = _decimals(fmt or "")
        if "%" in (fmt or "") and d is not None:
            return f"{v * 100:.{d}f}%"
        if d is not None and isinstance(v, float):
            return f"{v:.{d}f}"
        if isinstance(v, float):
            return str(int(v)) if v.is_integer() and abs(v) < 1e15 else format(v, ".12g")
        return str(v)
    s = str(v).replace("_x000D_", "").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.strip() for line in s.split("\n")).strip()


def _quote(sheet: str) -> str:
    return f"'{sheet}'" if re.search(r"[^A-Za-z0-9_]", sheet) else sheet


def _addr(r: int, c: int) -> str:
    return f"{get_column_letter(c)}{r}"


class _Sheet:
    """Visible, non-empty cells of one worksheet (1-based row / column)."""

    def __init__(self, ws, formulas: dict[tuple[int, int], str]):
        self.name = ws.title
        hidden_r = {r for r, d in ws.row_dimensions.items() if d.hidden}
        hidden_c = set()
        for d in ws.column_dimensions.values():
            if d.hidden and d.min and d.max:
                hidden_c.update(range(d.min, d.max + 1))
        self.text: dict[tuple[int, int], str] = {}
        self.style: dict[tuple[int, int], tuple[bool, bool]] = {}   # (bold, filled)
        for (r, c), cell in getattr(ws, "_cells", {}).items():
            if r in hidden_r or c in hidden_c:
                continue
            v = cell.value
            if (v is None or v == "") and (r, c) in formulas:
                t = formulas[(r, c)]
            else:
                t = cell_text(v, cell.number_format)
            if not t:
                continue
            self.text[(r, c)] = t
            fill = cell.fill
            filled = bool(fill is not None and fill.fill_type == "solid"
                          and str(getattr(fill.fgColor, "rgb", "") or "") not in _WHITE)
            self.style[(r, c)] = (bool(cell.font and cell.font.b), filled)
        # merged ranges: value at the top-left cell, the rest counts as filled
        self.merge_of: dict[tuple[int, int], tuple[int, int, int, int]] = {}
        for m in ws.merged_cells.ranges:
            r0, c0, r1, c1 = m.min_row, m.min_col, m.max_row, m.max_col
            if (r0, c0) not in self.text:
                continue
            for r in range(r0, r1 + 1):
                for c in range(c0, c1 + 1):
                    if r not in hidden_r and c not in hidden_c:
                        self.merge_of[(r, c)] = (r0, c0, r1, c1)

    def filled(self) -> set[tuple[int, int]]:
        return set(self.text) | set(self.merge_of)

    def regions(self) -> list[list[tuple[int, int]]]:
        todo = self.filled()
        out = []
        while todo:
            start = min(todo)
            stack, comp = [start], []
            todo.discard(start)
            while stack:
                r, c = stack.pop()
                comp.append((r, c))
                for dr in (-1, 0, 1):
                    for dc in (-1, 0, 1):
                        n = (r + dr, c + dc)
                        if n in todo:
                            todo.discard(n)
                            stack.append(n)
            out.append(comp)
        return sorted(out, key=lambda comp: (min(r for r, _ in comp), min(c for _, c in comp)))


def _row_values(sh: _Sheet, r: int, c0: int, c1: int) -> list[tuple[int, str]]:
    return [(c, sh.text[(r, c)]) for c in range(c0, c1 + 1) if (r, c) in sh.text]


def _region_blocks(sh: _Sheet, comp: list[tuple[int, int]], sheet_no: int) -> list[Block]:
    rows_used = sorted({r for r, _ in comp})
    r0, r1 = rows_used[0], rows_used[-1]
    c0, c1 = min(c for _, c in comp), max(c for _, c in comp)
    cells = set(comp)

    def para(r: int, c: int, text: str, kind="paragraph") -> Block:
        b = Block(id="", page=sheet_no, order=0, type=kind, role="body", text=text, bbox=None,
                  loc=f"{_quote(sh.name)}!{_addr(r, c)}")
        b.__dict__["_cell"] = (r, c)
        return b

    def vals(r):
        return [(c, t) for c, t in _row_values(sh, r, c0, c1) if (r, c) in cells]

    # 1. title rows on top, note rows at the bottom
    titles, notes = [], []
    while r0 < r1:
        v, below = vals(r0), vals(r0 + 1)
        if len(v) == 1 and len(below) >= 2 and not is_data_number(v[0][1]):
            titles.append((r0, v[0][0], v[0][1]))
            r0 += 1
        elif not v:
            r0 += 1
        else:
            break
    while r1 > r0:
        v, above = vals(r1), vals(r1 - 1)
        if len(v) == 1 and v[0][0] == c0 and not is_data_number(v[0][1]) and (
                _NOTE_RX.match(v[0][1]) or (len(v[0][1]) > 60 and len(above) >= 2)):
            notes.insert(0, (r1, v[0][0], v[0][1]))
            r1 -= 1
        elif not v:
            r1 -= 1
        else:
            break

    out: list[Block] = []
    caption = None
    if titles:
        caption = titles[-1][2].replace("\n", " ")
        out += [para(r, c, t) for r, c, t in titles[:-1]]

    # 2. text, not a table: a single cell, or one column of long text
    body = [(r, c, sh.text[(r, c)]) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)
            if (r, c) in sh.text and (r, c) in cells]
    cols = {c for _, c, _ in body}
    if len(body) <= 1 or (len(cols) == 1 and (len(body) < 3 or
                                              sum(len(t) for *_, t in body) / len(body) > 60)):
        if caption:
            out.append(para(*titles[-1]))
        out += [para(r, c, t) for r, c, t in body]
        out += [para(r, c, t) for r, c, t in notes]
        return out

    # 3. table grid (merged cells: value at the top-left, groups per row, vertical merges copied later)
    rows, spans, vmerge, styles = [], [], [], []
    for ri, r in enumerate(range(r0, r1 + 1)):
        row, groups, st = [], [], []
        c = c0
        while c <= c1:
            m = sh.merge_of.get((r, c))
            text = sh.text.get((r, c), "") if (r, c) in cells else ""
            if m:
                mr0, mc0, mr1, mc1 = m
                width = min(mc1, c1) - c + 1
                if r > mr0:
                    text = ""
                    vmerge += [(ri, j) for j in range(len(row), len(row) + width)]
                else:
                    text = sh.text.get((mr0, mc0), "") if c == mc0 else ""
                groups.append((len(row), len(row) + width - 1))
                row += [text] + [""] * (width - 1)
                st.append(sh.style.get((mr0, mc0), (False, False)))
                c += width
                continue
            groups.append((len(row), len(row)))
            row.append(text)
            if text:
                st.append(sh.style.get((r, c), (False, False)))
            c += 1
        rows.append(row)
        spans.append(groups)
        styles.append(st)
    keep_rows = [i for i, r in enumerate(rows) if any(x.strip() for x in r)]
    styles = [styles[i] for i in keep_rows]
    rows, spans, vmerge = clean_grid(rows, spans, vmerge)

    # header: leading rows that are all bold / filled and hold no data numbers; no signal when the whole
    # table is styled the same way (then the PDF heuristic decides)
    def styled(i: int) -> bool:
        return bool(styles[i]) and all(b or f for b, f in styles[i]) and not any(is_data_number(x) for x in rows[i])
    hint = 0
    while hint < min(5, len(rows) - 1) and styled(hint):
        hint += 1
    if hint and all(styled(i) or not styles[i] for i in range(len(rows))):
        hint = 0
    if not hint and len(rows) > 1 and all(x.strip() and not is_data_number(x) for x in rows[0]) and any(
            is_data_number(r[j]) for r in rows[1:] for j in range(len(r))):
        hint = 1                                   # unstyled sheet: a row of names above numeric columns
    first_bold = bool(styles and styles[0] and all(b for b, _ in styles[0]))

    t = Block(id="", page=sheet_no, order=0, type="table", role="body", text="", bbox=None, rows=rows,
              loc=f"{_quote(sh.name)}!{_addr(r0, c0)}:{_addr(r1, c1)}")
    t.__dict__.update(_spans=spans, _vmerge=vmerge, _first_bold=first_bold,
                      _header_hint=hint if 0 < hint < len(rows) else None, _caption=caption,
                      _box=(r0, c0, r1, c1))
    out.append(t)
    out += [para(r, c, txt) for r, c, txt in notes]
    return out


def _attach_lone_titles(blocks: list[Block]) -> list[Block]:
    """A short one-line paragraph 1-2 rows above a table without caption, inside its columns, becomes the caption."""
    drop = set()
    for b in blocks:
        box = b.__dict__.get("_box")
        if b.type != "table" or b.__dict__.get("_caption") or not box:
            continue
        r0, c0, _, c1 = box
        for i, p in enumerate(blocks):
            cell = p.__dict__.get("_cell")
            if (p.type == "paragraph" and i not in drop and cell and r0 - 2 <= cell[0] < r0 and c0 <= cell[1] <= c1
                    and len(p.text) <= 200 and "\n" not in p.text):
                b.__dict__["_caption"] = p.text
                drop.add(i)
                break
    return [b for i, b in enumerate(blocks) if i not in drop]


def _formula_cells(path: Path) -> dict[str, dict[tuple[int, int], str]]:
    """Formulas per sheet, only used where the file has no cached result."""
    out: dict[str, dict[tuple[int, int], str]] = {}
    wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        for ws in wb.worksheets:
            f = {}
            for row in ws.iter_rows():
                for cell in row:
                    v = getattr(cell, "value", None)
                    if isinstance(v, str) and v.startswith("="):
                        f[(cell.row, cell.column)] = v
            out[ws.title] = f
    finally:
        wb.close()
    return out


def parse(path: str | Path, file_name: str | None = None,
          progress: Callable[[float], None] | None = None) -> ParsedDocument:
    path = Path(path)
    report = progress or (lambda _: None)
    report(0.0)
    wb = openpyxl.load_workbook(path, data_only=True)
    try:
        visible = [ws for ws in wb.worksheets if ws.sheet_state == "visible"]
        # data_only shows cached results; read the formulas only when some formula has none
        formulas = _formula_cells(path) if _has_uncached(path) else {}
        report(0.1)
        pages, body = [], []
        for i, ws in enumerate(visible, 1):
            sh = _Sheet(ws, formulas.get(ws.title, {}))
            page = Page(number=i, kind="sheet", name=ws.title)
            blocks: list[Block] = [Block(id="", page=i, order=0, type="heading", role="body", text=ws.title,
                                         bbox=None, heading_level=1, loc=f"{_quote(ws.title)}!A1")]
            for comp in sh.regions():
                blocks += _region_blocks(sh, comp, i)
            blocks = _attach_lone_titles(blocks)
            for b in blocks:
                b.order = len(body)
                b.id = f"p{i}-b{b.order}"
                body.append(b)
                page.blocks.append(b)
            pages.append(page)
            report(0.1 + 0.85 * i / max(1, len(visible)))
    finally:
        wb.close()
    if not pages:
        pages = [Page(number=1, kind="empty")]
    sections = build_sections(body)
    report(1.0)
    return ParsedDocument(file=file_name or path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          pages=pages, sections=sections, format="xlsx")


_UNCACHED = re.compile(rb"(</f>|<f\b[^>]*/>)\s*(<v\s*/>|<v>\s*</v>)?\s*</c>")


def _has_uncached(path: Path) -> bool:
    """Is there a formula cell without a cached value (<c><f>..</f></c> with no <v>)? Files written by a script
    and never opened in Excel look like that; openpyxl data_only then returns None for them."""
    with zipfile.ZipFile(path) as z:
        return any(_UNCACHED.search(z.read(n)) for n in z.namelist()
                   if n.startswith("xl/worksheets/") and n.endswith(".xml"))
