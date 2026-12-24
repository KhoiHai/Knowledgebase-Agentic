"""Folder and file names as metadata (step 2): dates, periods and labels found in the path.

These are hints only, kept in the inventory for later steps (e.g. Path Guidance adds a Date column
to tables whose rows carry only the day, like business_14/2025/07/ban_hang.csv).
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import PurePosixPath

from ..textnorm import words

_DAY = re.compile(r"(?<!\d)(\d{1,2})[-._](\d{1,2})[-._](20\d{2})(?!\d)")          # 01-07-2025
_YEAR_MONTH = re.compile(r"(?<!\d)(20\d{2})[-/._](\d{1,2})(?![\d.])")              # 2025-10, 2025/07
_MONTH_YEAR = re.compile(r"(?<![\dA-Za-z.])(\d{1,2})[-._](20\d{2})(?!\d)")               # 12.2025, 08-2025
_NAMED_MONTH = re.compile(r"(?:^|[^a-z])(?:thang|t) ?(\d{1,2}) (20\d{2})(?!\d)")    # Thang11_2025, T12_2025
_QUARTER = re.compile(r"(?:^|[^a-z])q([1-4]) (20\d{2})(?!\d)|(?<!\d)(20\d{2}) q([1-4])(?![\d])")
_YEAR = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_ORDER_PREFIX = re.compile(r"^\d{1,3}[_\-. ]+")                                      # "01_BanHang" -> "BanHang"


def _valid_month(m: str) -> bool:
    return 1 <= int(m) <= 12


def path_hints(rel_path: str) -> dict:
    p = PurePosixPath(rel_path)
    text = "/".join(p.parts[:-1] + (p.stem,))
    folded = " / ".join(words(part) for part in p.parts[:-1] + (p.stem,))
    hints: dict = {"folders": [_ORDER_PREFIX.sub("", part) for part in p.parts[:-1]]}

    if days := [m for m in _DAY.finditer(text) if _valid_month(m[2])]:
        d, m, y = days[-1].groups()
        try:
            hints["date"] = date(int(y), int(m), int(d)).isoformat()
        except ValueError:
            pass
    months = [(y, m) for y, m in _YEAR_MONTH.findall(text) if _valid_month(m)]
    months += [(y, m) for m, y in _MONTH_YEAR.findall(text) if _valid_month(m)]
    months += [(y, m) for m, y in _NAMED_MONTH.findall(folded) if _valid_month(m)]
    if months:
        y, m = months[-1]
        hints["month"] = f"{y}-{int(m):02d}"
    if quarters := _QUARTER.findall(folded):
        q1, y1, y2, q2 = quarters[-1]
        hints["quarter"] = f"{y1 or y2}-Q{q1 or q2}"
    if years := _YEAR.findall(text):
        hints["year"] = int(years[-1])
    return hints
