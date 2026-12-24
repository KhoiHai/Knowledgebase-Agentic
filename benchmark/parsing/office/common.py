"""
Shared by the DOCX and XLSX parsers: turn a flat list of body blocks (already in reading order, headings
with their level set) into sections, and finish tables with the PDF table code (header rows, labels).

Unlike PDF there is no geometry: blocks have bbox None and a `loc` ("p12", "t3", "Sheet1!A1:F20").
Temporary attributes a table block may carry (removed at the end):
  _spans        per row, the column groups [(a, b), ...] of its cells (merged cells span a..b)
  _vmerge       [(r, c), ...] cells that continue a vertical merge from the row above
  _header_hint  header row count known from the file (Word "repeat header row", Excel bold header)
  _first_bold   first row is bold (used by the header heuristic when there is no hint)
  _caption      "Bảng 3: ..." found next to the table
"""
from __future__ import annotations

from ..models import Block, Element, Section, part_of
from ..tables.headers import finalize_tables

_TEMP = ("_spans", "_vmerge", "_header_hint", "_first_bold", "_caption")   # copied onto the table element


def clean_grid(rows: list[list[str]], spans: list[list[tuple[int, int]]], vmerge: list[tuple[int, int]]):
    """Drop fully empty rows and columns, keeping spans and vertical merges in step. Pads rows to the same width."""
    ncol = max((len(r) for r in rows), default=0)
    rows = [list(r) + [""] * (ncol - len(r)) for r in rows]
    keep_r = [i for i, r in enumerate(rows) if any(c.strip() for c in r)]
    keep_c = [j for j in range(ncol) if any(rows[i][j].strip() for i in keep_r)]
    if len(keep_r) == len(rows) and len(keep_c) == ncol:
        return rows, spans, vmerge
    cmap = {j: k for k, j in enumerate(keep_c)}
    rmap = {i: k for k, i in enumerate(keep_r)}

    def remap(a: int, b: int):
        inside = [cmap[j] for j in range(a, b + 1) if j in cmap]
        return (inside[0], inside[-1]) if inside else None

    new_rows = [[rows[i][j] for j in keep_c] for i in keep_r]
    new_spans = []
    for i in keep_r:
        groups = [remap(a, b) for a, b in (spans[i] if i < len(spans) else [])]
        new_spans.append([g for g in groups if g is not None])
    new_vm = [(rmap[r], cmap[c]) for r, c in vmerge if r in rmap and c in cmap]
    return new_rows, new_spans, new_vm


def build_sections(body: list[Block]) -> list[Section]:
    sections: list[Section] = [Section(id="s0", heading=None, level=0)]
    stack: list[tuple[int, str]] = []
    n = 0
    for b in body:
        if b.type == "heading":
            level = b.heading_level or 1
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, b.text))
            b.heading_path = [t for _, t in stack]
            sections.append(Section(id=f"s{len(sections)}", heading=b.text, level=level,
                                    path=list(b.heading_path), heading_parts=[part_of(b)]))
            continue
        sec = sections[-1]
        b.heading_path = list(sec.path)
        el = Element(id=f"e{n}", type=b.type, text=b.text, parts=[part_of(b)],
                     rows=[list(r) for r in b.rows] if b.rows else None)
        if b.type == "table":
            for k in _TEMP:
                if k in b.__dict__:
                    el.__dict__[k] = b.__dict__[k]
            el.caption = b.__dict__.get("_caption")
        sec.elements.append(el)
        n += 1
    if not sections[0].elements:
        sections.pop(0)

    finalize_tables(sections, [])           # header rows + labels (captions are already set)
    for s in sections:
        for e in s.elements:
            if e.type == "table" and e.rows:
                _fill_down(e)
            for k in [k for k in e.__dict__ if k.startswith("_")]:
                e.__dict__.pop(k)
    for b in body:
        for k in [k for k in b.__dict__ if k.startswith("_")]:
            b.__dict__.pop(k)
    return sections


def _fill_down(e: Element) -> None:
    """Copy a vertically merged cell into the body rows it covers, so each row reads on its own
    (header rows keep the merge: labels already join the tiers)."""
    for r, c in sorted(e.__dict__.get("_vmerge") or []):
        if r >= e.header_rows and r > 0 and c < len(e.rows[r]) and not e.rows[r][c]:
            e.rows[r][c] = e.rows[r - 1][c] if c < len(e.rows[r - 1]) else ""
