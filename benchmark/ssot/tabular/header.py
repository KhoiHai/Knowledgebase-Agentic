"""Header rows of a block and the column names built from them.

A header row holds only labels (no number, no date). A second or third header row is accepted only
under a row of merged group labels, e.g. business_08:

    | Ngày | Đơn hàng          | Chi tiết món                     |
    |      | Mã đơn | Khách hàng | Mã món | Tên món | ... | Thành tiền |

Column names use the lowest label ('Mã đơn'); the full path is kept for the manifest and used
only to tell apart columns whose lowest label repeats.
"""
from __future__ import annotations

from ..config import MAX_HEADER_ROWS
from ..textnorm import clean_str
from .model import Cell, is_blank
from .values import parse_datetime, parse_number


def is_label(v: Cell) -> bool:
    return isinstance(v, str) and parse_number(v) is None and parse_datetime(v) is None


def _distinct(row: list[Cell]) -> list[Cell]:
    return list(dict.fromkeys(v for v in row if not is_blank(v)))


def _has_group_labels(row: list[Cell]) -> bool:
    """Adjacent equal labels: a merged cell spanning several columns."""
    return any(not is_blank(a) and a == b for a, b in zip(row, row[1:]))


def count_header_rows(rows: list[list[Cell]]) -> int:
    if len(rows) < 2:
        return 0
    width = len(rows[0])
    n = 0
    for i, row in enumerate(rows[:MAX_HEADER_ROWS]):
        values = [v for v in row if not is_blank(v)]
        if not values or not all(is_label(v) for v in values):
            break
        if i == 0 and len(values) < min(2, width):
            break
        if i > 0 and (not _has_group_labels(rows[i - 1]) or len(values) < width / 2):
            break
        n += 1
    return n if n < len(rows) else 0


def column_names(header_rows: list[list[Cell]], width: int) -> list[str]:
    paths = []
    for j in range(width):
        labels = [clean_str(h[j]) for h in header_rows if j < len(h) and not is_blank(h[j])]
        paths.append(list(dict.fromkeys(labels)))
    names = [p[-1] if p else f"col_{j + 1}" for j, p in enumerate(paths)]
    for j, name in enumerate(names):
        if names.count(name) > 1 and len(paths[j]) > 1:
            names[j] = " / ".join(paths[j])
    return dedupe(names)


def dedupe(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for name in names:
        key = name.lower()
        seen[key] = seen.get(key, 0) + 1
        out.append(name if seen[key] == 1 else f"{name} ({seen[key]})")
    return out


def title_rows(rows: list[list[Cell]]) -> int:
    """Leading single-value rows (a title merged across the table, 'Đơn vị tiền: đồng')."""
    n = 0
    while n < len(rows) - 1 and len(_distinct(rows[n])) <= 1 and len(rows[n]) > 1:
        n += 1
    return n
