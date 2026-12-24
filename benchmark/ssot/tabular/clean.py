"""Clean a table's body so that every remaining row is one record.

Removed rows (counted in the manifest by reason):
  empty            no value at all
  repeated_header  the header printed again (page breaks in PDF, pasted blocks in Excel)
  section          a single value across the row: 'THÁNG 03/2026', a note line
  total            'Cộng ngày ...', 'Tổng cộng', 'Cộng tiền hàng' with only a few values

Outline columns are filled down: a sales book that writes the date / order id / customer only on
the first line of each group (business_08) gets them repeated on every line.
"""
from __future__ import annotations

import re

from ..textnorm import fold
from .model import Cell, RawTable, is_blank

_TOTAL = re.compile(r"^(tong|cong|total|grand total|subtotal|sum|tong cuoi|thanh tien sau|ket chuyen)\b")


def _distinct(row: list[Cell]) -> list[Cell]:
    return list(dict.fromkeys(v for v in row if not is_blank(v)))


def _first_text(row: list[Cell]) -> str:
    return next((fold(v) for v in row if isinstance(v, str) and v.strip()), "")


def _is_total(row: list[Cell], width: int) -> bool:
    return bool(_TOTAL.match(_first_text(row))) and len(_distinct(row)) <= max(2, int(width * 0.6))


def outline_columns(rows: list[list[Cell]]) -> list[int]:
    """Leading columns written once per group, then left blank until the next group.

    Column j is an outline column when it has blanks, every row where it is blank is also blank in
    all outline columns to its left, and either it starts a new level (no two successive values
    equal) or it is blank exactly where an outline column on its left is (an attribute of that
    level, e.g. the customer of an order).
    """
    if len(rows) < 3:
        return []
    width = len(rows[0])
    found: list[int] = []
    patterns: list[tuple[bool, ...]] = []
    for j in range(width):
        blank = tuple(is_blank(r[j]) for r in rows)
        if not any(blank):
            continue                                   # always filled: neither blocks nor joins the outline
        if all(blank) or blank[0] or sum(blank) / len(blank) > 0.95:
            break
        left_blank_too = all(all(blank_k[i] for blank_k in patterns) for i, b in enumerate(blank) if b)
        if not left_blank_too:
            break
        values = [r[j] for r, b in zip(rows, blank) if not b]
        new_level = all(a != b for a, b in zip(values, values[1:]))
        if new_level or blank in patterns:
            found.append(j)
            patterns.append(blank)
        else:
            break
    return found


def clean_table(t: RawTable) -> RawTable:
    width = len(t.columns)
    header_keys = [tuple(fold(v) for v in h) for h in t.header_rows] + [tuple(fold(c) for c in t.columns)]

    t.keep_rows([any(not is_blank(v) for v in r) for r in t.rows], "empty")
    t.keep_rows([tuple(fold(v) if not is_blank(v) else "" for v in r) not in header_keys for r in t.rows],
                "repeated_header")
    if width >= 3:
        t.keep_rows([len(_distinct(r)) > 1 for r in t.rows], "section")
    t.keep_rows([not _is_total(r, width) for r in t.rows], "total")

    for j in outline_columns(t.rows):
        last: Cell = None
        for r in t.rows:
            if is_blank(r[j]):
                r[j] = last
            else:
                last = r[j]

    empty_cols = [j for j, c in enumerate(t.columns)
                  if c.startswith("col_") and all(is_blank(r[j]) for r in t.rows)]
    if empty_cols:
        t.columns = [c for j, c in enumerate(t.columns) if j not in empty_cols]
        t.rows = [[v for j, v in enumerate(r) if j not in empty_cols] for r in t.rows]
    return t
