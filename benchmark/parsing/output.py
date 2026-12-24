"""Output: document.json (to_dict), plus Markdown (for the LLM) and HTML (for viewing) rendered from it.

document.json:
{
  "document": {file, format, sha256, page_count},   format: pdf | docx | xlsx
  "pages":    [{number, kind, name?}],          kind: digital | scanned_with_ocr | scanned | empty | sheet
                                                docx: pages as last rendered by Word; xlsx: one per sheet
  "sections": [{id, heading, level, path, page,  in reading order
                elements: [ {id, type: paragraph|list_item, text, source: [{page, bbox}]}
                          | {id, type: "table_ref", ref: "T1"} ]}],
  "tables":   {"T1": {caption, section, source: [{page, bbox}], header: [[...]], labels: [...], rows: [[...]]}},
  "floats":   [{type, text, page, bbox}]        footnotes, figure captions...
}
source entries: {page, bbox} for PDF; docx / xlsx have bbox null and a "loc" instead
("p12" = 12th body paragraph, "t3" = 3rd table; xlsx "Sheet1!A1:F20").
"""
from __future__ import annotations

import html

from .models import ParsedDocument

NL = "\n"


# Output document.json
def to_dict(doc: ParsedDocument) -> dict:
    def box(b):
        return [round(x, 1) for x in b] if b is not None else None

    def src(parts):
        return [{"page": p.page, "bbox": box(p.bbox), **({"loc": p.loc} if p.loc else {})} for p in parts]

    sections, tables, used_caps = [], {}, set()
    for s in doc.sections:
        elements = []
        for e in s.elements:
            if e.type == "table" and e.rows:
                tid = f"T{len(tables) + 1}"
                tables[tid] = {"caption": e.caption, "section": s.id, "source": src(e.parts),
                               "header": e.rows[:e.header_rows], "labels": e.labels,
                               "rows": e.rows[e.header_rows:]}
                if e.caption_block:
                    used_caps.add(e.caption_block)
                elements.append({"id": e.id, "type": "table_ref", "ref": tid})
            else:
                elements.append({"id": e.id, "type": e.type, "text": e.text, "source": src(e.parts)})
        first = (s.heading_parts or [p for e in s.elements for p in e.parts][:1] or [None])[0]
        sections.append({"id": s.id, "heading": s.heading, "level": s.level, "path": s.path,
                         "page": first.page if first else None, "elements": elements})
    return {
        "document": {"file": doc.file, "format": doc.format, "sha256": doc.sha256, "page_count": len(doc.pages)},
        "pages": [{"number": p.number, "kind": p.kind, **({"name": p.name} if p.name else {})} for p in doc.pages],
        "sections": sections,
        "tables": tables,
        "floats": [{"type": b.type, "text": b.text, "page": b.page, "bbox": box(b.bbox)}
                   for b in doc.blocks("float") if b.id not in used_caps],
    }


def _pages_of(src: list[dict]) -> str:
    return ", ".join(str(p) for p in sorted({x["page"] for x in src}))


def _where(src: list[dict]) -> str:
    """Citation for Markdown comments: "page: 3", plus "loc: ..." for docx / xlsx."""
    locs = [x["loc"] for x in src if x.get("loc")]
    return f"page: {_pages_of(src)}" + (f" · loc: {', '.join(locs)}" if locs else "")


# Parsing Markdown (for the LLM / chunker)
def render_markdown(d: dict) -> str:
    """Markdown with hidden <!-- id, page --> comments for citations.
    <!-- T1 --> ... <!-- /T1 --> marks table boundaries so a chunker never splits a table."""
    doc = d["document"]
    out = [f"<!-- document: {doc['file']} · {'sheets' if doc.get('format') == 'xlsx' else 'pages'}: {doc['page_count']} · sha256: {(doc.get('sha256') or '')[:12]} -->"]
    no_text = [p for p in d["pages"] if p["kind"] in ("scanned", "empty")]
    if no_text:
        out.append("<!-- trang không có chữ: " + ", ".join(f"{p['number']} ({p['kind']})" for p in no_text) + " -->")
    out.append("")
    for s in d["sections"]:
        if s["heading"]:
            out += ["#" * min(max(s["level"], 1), 6) + " " + s["heading"],
                    f"<!-- {s['id']} · page: {s['page']} · path: {' › '.join(s['path'])} -->", ""]
        for e in s["elements"]:
            if e["type"] == "table_ref":
                tid = e["ref"]
                t = d["tables"][tid]
                out.append(f"<!-- {tid} · {_where(t['source'])} -->")
                if t.get("caption"):
                    out += [f"**{t['caption']}**", ""]
                out += [table_markdown(t["header"], t["rows"], t.get("labels")), f"<!-- /{tid} -->", ""]
                continue
            out.append(f"<!-- {e['id']} · {_where(e['source'])} -->")
            out += [("- " if e["type"] == "list_item" else "") + e["text"], ""]
    if d.get("floats"):
        out += ["---", "<!-- floats: chú thích cuối trang, chú thích hình… (ngoài luồng đọc chính) -->", ""]
        for f in d["floats"]:
            out += [f"<!-- {f['type']} · page: {f['page']} -->", "> " + f["text"].replace(NL, NL + "> "), ""]
    return NL.join(out).rstrip() + NL

def table_markdown(header: list[list[str]], rows: list[list[str]], labels: list[str] | None = None) -> str:
    """GFM table. Multi-tier headers use the joined column labels."""
    ncol = max((len(r) for r in header + rows), default=0)
    if not ncol:
        return ""
    esc = lambda c: c.replace("|", "\\|").replace(NL, " ")  # noqa: E731
    fill = lambda r: [esc(c) for c in r] + [""] * (ncol - len(r))  # noqa: E731
    head = fill(header[-1]) if header else [""] * ncol
    if len(header) > 1 or (labels and any(labels)):
        names = labels or [" / ".join(dict.fromkeys(h[j] for h in header if j < len(h) and h[j])) for j in range(ncol)]
        head = ([esc(x) for x in names] + [""] * ncol)[:ncol]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * ncol]
    out += ["| " + " | ".join(fill(r)) + " |" for r in rows]
    return NL.join(out)



# Parsing HTML (for viewing / debugging)
_CSS = ("body{font-family:system-ui,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;line-height:1.55}"
        "table{border-collapse:collapse;margin:12px 0;font-size:14px;display:block;overflow-x:auto}"
        "th,td{border:1px solid #bbb;padding:4px 8px;vertical-align:top}th{background:#eef2f7}"
        "caption{font-weight:600;text-align:left;padding:4px 0}.meta{color:#666;font-size:12px}"
        "aside{color:#555;font-size:13px;border-left:3px solid #ccc;padding-left:8px}")


def _header_html(header: list[list[str]], ncol: int) -> list[str]:
    """Header rows as <th>. In upper tiers, a cell plus the empty cells after it (filled in a lower tier)
    becomes one colspan cell."""
    rows = []
    for i, r in enumerate(header):
        r = list(r) + [""] * (ncol - len(r))
        last = i == len(header) - 1
        cells, j = [], 0
        while j < ncol:
            k = j + 1
            if not last and r[j]:
                while k < ncol and not r[k] and any((h + [""] * ncol)[k] for h in header[i + 1:]):
                    k += 1
            span = f' colspan="{k - j}"' if k - j > 1 else ""
            cells.append(f"<th{span}>{html.escape(r[j])}</th>")
            j = k
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return rows


def render_html(d: dict) -> str:
    esc = lambda x: html.escape(str(x or ""))  # noqa: E731
    doc = d["document"]
    out = ["<!doctype html>", '<html lang="vi"><head><meta charset="utf-8">',
           f"<title>{esc(doc['file'])}</title><style>{_CSS}</style></head><body>",
           f'<p class="meta">{esc(doc["file"])} · {doc["page_count"]} trang</p>']
    for s in d["sections"]:
        if s["heading"]:
            lv = min(max(s["level"], 1), 6)
            out.append(f'<h{lv} data-id="{s["id"]}" data-page="{s["page"]}">{esc(s["heading"])}</h{lv}>')
        in_list = False
        for e in s["elements"]:
            if (e["type"] == "list_item") != in_list:
                in_list = not in_list
                out.append("<ul>" if in_list else "</ul>")
            if e["type"] == "table_ref":
                t = d["tables"][e["ref"]]
                ncol = max((len(r) for r in t["header"] + t["rows"]), default=0)
                out.append(f'<table data-id="{e["ref"]}" data-page="{_pages_of(t["source"])}">')
                if t.get("caption"):
                    out.append(f"<caption>{esc(t['caption'])}</caption>")
                if t["header"]:
                    out += ["<thead>", *_header_html(t["header"], ncol), "</thead>"]
                out.append("<tbody>")
                for r in t["rows"]:
                    out.append("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in list(r) + [""] * (ncol - len(r))) + "</tr>")
                out += ["</tbody>", "</table>"]
                continue
            tag = "li" if e["type"] == "list_item" else "p"
            out.append(f'<{tag} data-id="{e["id"]}" data-page="{_pages_of(e["source"])}">{esc(e["text"])}</{tag}>')
        if in_list:
            out.append("</ul>")
    if d.get("floats"):
        out.append("<hr><aside><p><b>Khối phụ</b> (chú thích cuối trang, chú thích hình…)</p>")
        out += [f'<p data-page="{f["page"]}">{esc(f["text"])}</p>' for f in d["floats"]]
        out.append("</aside>")
    out.append("</body></html>")
    return NL.join(out) + NL