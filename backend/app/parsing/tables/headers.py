"""
Table post-processing: number of header rows, full column labels, and caption attachment.
"""
from __future__ import annotations

import re

from ..models import Block, Section

_NUMERIC = re.compile(r"^[\s(+\-−~≈]*[\d][\d.,\s]*%?\)?$")
_TABLE_CAP = re.compile(r"^(Bảng|Table|Biểu)\s*\d", re.I)
_YEAR = re.compile(r"^(19|20)\d{2}$")


def _is_numeric(c: str) -> bool:
    return bool(_NUMERIC.match(c.strip())) if c.strip() else False


def is_data_number(c: str) -> bool:
    """Numeric cell that is not a year ("2022" in a header row is a label)."""
    return _is_numeric(c) and not _YEAR.match(c.strip())


def _labels(header: list[list[str]], spans: list, ncol: int) -> list[str]:
    """
    Column label = its header tiers joined with " / ". A merged header cell is copied to every column it
    spans
    """
    out = []
    for j in range(ncol):
        parts = []
        for r, row in enumerate(header):
            text = row[j] if j < len(row) else ""
            if r < len(spans):
                g = next(((a, b) for a, b in spans[r] if a <= j <= b), None)
                if g is not None:
                    text = row[g[0]]
            if text and (not parts or parts[-1] != text):
                parts.append(text)
        out.append(" / ".join(parts))
    return out


def _header_rows(rows: list[list[str]], first_bold: bool, spans: list | None = None) -> int:
    """
    Number of header rows (0-5). Header rows hold no data numbers (years are allowed).
    First row: its non-empty cells (merged cells counted fully) cover >= 50% of the columns, ignoring an
    empty top-left corner. Next rows: no data, and either an empty label column or a merged cell above.
    A 2-column "label | value" table has no header unless its first row is bold.
    """
    if len(rows) < 2:
        return 0
    ncol = max(len(r) for r in rows)
    r0 = rows[0]
    if any(is_data_number(c) for c in r0):
        return 0
    if ncol == 2 and not first_bold:
        return 0
    groups = spans[0] if spans else [(j, j) for j, c in enumerate(r0) if c.strip()]
    covered = sum(b - a + 1 for a, b in groups if a < len(r0) and r0[a].strip())
    stub = 0 if r0[0].strip() else 1                # empty corner cell is not counted
    if covered < 0.5 * (ncol - stub):
        return 0
    n = 1
    while n < min(5, len(rows) - 1):
        r = rows[n]
        if not any(c.strip() for c in r) or any(is_data_number(c) for c in r):
            break
        prev_merged = bool(spans) and n - 1 < len(spans) and any(b > a for a, b in spans[n - 1])
        if r[0].strip() and not prev_merged:        # label column has text -> data or group row
            break
        n += 1
    return n


def finalize_tables(sections: list[Section], floats: list[Block]) -> None:
    """
    Set header_rows and labels of every table, and attach a "Bảng 4: ..." caption found right above/below it.
    """
    caps = [b for b in floats if b.reason == "caption" and _TABLE_CAP.match(b.text)]
    for s in sections:
        for e in s.elements:
            if e.type != "table" or not e.rows:
                continue
            spans = e.__dict__.get("_spans") or []
            hint = e.__dict__.get("_header_hint")
            # docling's header count when it reports one, otherwise the rules above
            e.header_rows = hint if hint else _header_rows(e.rows, e.__dict__.get("_first_bold", False), spans)
            e.labels = _labels(e.rows[:e.header_rows], spans[:e.header_rows], max(len(r) for r in e.rows))
            top, bot = e.parts[0], e.parts[-1]
            best, dist = None, 45.0
            for c in caps:
                cx0, cy0, cx1, cy1 = c.bbox
                for part, above in ((top, True), (bot, False)):
                    px0, py0, px1, py1 = part.bbox
                    if c.page != part.page or cx1 < px0 or cx0 > px1:
                        continue
                    d = (py0 - cy1) if above else (cy0 - py1)
                    if -3 <= d < dist:
                        best, dist = c, d
            if best is not None:
                e.caption = best.text.replace(chr(10), " ")
                e.caption_block = best.id
                caps = [c for c in caps if c is not best]
            elif e.__dict__.get("_title"):   # title tagged as a page header (repeated on every page)
                e.caption = e.__dict__["_title"]
