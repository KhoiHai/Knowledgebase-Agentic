"""
Merge a table that continues from the bottom of one page onto the top of the next.
"""
from __future__ import annotations

import re

from ..layout.paragraphs import HYPHENS
from ..models import Block, Element, part_of
from .headers import is_data_number

_CONTINUED = re.compile(r"\(?\s*(tiếp theo|tiếp|continued|cont\.?)\s*\)?", re.I)


def _same_header_row(a: list[str], b: list[str]) -> bool:
    """Equal header rows, ignoring whitespace, case and "(continued)" markers."""
    f = lambda r: [re.sub(r"\s+", "", _CONTINUED.sub("", c)).lower() for c in r]
    return any(c.strip() for c in a) and f(a) == f(b)


def _norm_title(t: str) -> str:
    return re.sub(r"\W+", "", _CONTINUED.sub("", t)).lower()


def merge_table(e: Element, prev: Block, b: Block, last_ids: set) -> bool:
    """
    Append table block `b` (top of page N+1) to table element `e` (ending page N) when the columns line up.
    Returns False when they are different tables.

    - header rows repeated on the new page are dropped
    - a first row that is the rest of a row cut in two (its non-empty cells start lowercase) is joined to
      the last row
    - cells are placed by x position, since the fragment may lack empty columns
    """
    if e.type != "table" or b.type != "table" or not e.rows or not b.rows:
        return False
    if b.page != prev.page + 1 or prev.id not in last_ids or not getattr(b, "_first_on_page", False):
        return False
    # different titles above the fragments -> different tables, even if the columns match
    ta, tb_title = getattr(prev, "_title", None), getattr(b, "_title", None)
    if ta and tb_title and _norm_title(ta) != _norm_title(tb_title):
        return False
    # the new fragment has its own title but the previous one has none -> a new table
    if tb_title and not ta:
        return False
    ca, tb = e.__dict__.get("_cols"), getattr(b, "_table", None)
    if not ca or tb is None or not tb.cols or len(tb.cols) > len(ca):
        return False
    mapping = []
    for x0, x1 in tb.cols:
        c = (x0 + x1) / 2
        j = next((j for j, (a0, a1) in enumerate(ca) if a0 - 3 <= c <= a1 + 3), None)
        if j is None or j in mapping:
            return False
        mapping.append(j)
    # left edges must nearly match (not two different tables stacked)
    if abs(ca[0][0] - tb.cols[0][0]) > 8 and mapping[0] == 0:
        return False
    rows = []
    for r in b.rows:
        nr = [""] * len(ca)
        for j, cell in zip(mapping, r):
            nr[j] = cell
        rows.append(nr)
    # drop the longest leading run equal to the table's first rows (repeated header), max 6 rows,
    # never dropping rows that hold data numbers
    k = 0
    while (k < min(6, len(rows), len(e.rows)) and _same_header_row(rows[k], e.rows[k])
           and not any(is_data_number(c) for c in rows[k])):
        k += 1
    rows = rows[k:]
    if rows:
        first, last = rows[0], e.rows[-1]
        filled = [j for j, c in enumerate(first) if c]
        cut = (any(not first[j] and last[j] for j in range(len(ca))) and filled
               and all(last[j] and (first[j][:1].islower() or last[j].endswith(HYPHENS)) for j in filled))
        if cut:
            for j in filled:
                sep = "" if last[j].endswith(HYPHENS) else " "
                last[j] = last[j] + sep + first[j]
            rows = rows[1:]
    e.rows.extend(rows)
    e.text = chr(10).join(" ".join(c for c in r if c) for r in e.rows)
    e.parts.append(part_of(b))
    return True
