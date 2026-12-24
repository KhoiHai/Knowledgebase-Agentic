"""Time periods written in sheet names, titles and file names.

    'T10', 'Tháng 7', 'thang_02_2026', 'T1-2026', '2026.03', 'BH_05_26', 'THÁNG 07/2025'  -> month
    'T6 (đến 30-6)'                                   -> month (until the 30th)
    'Tuần 1 (01.07-06.07)', '(01/07/2025 - 06/07/2025)' -> date range
    'Q4_2025', '2025H2'                               -> quarter, half year

Only what is certain: a month without a year takes the year of a wider scope (the file name);
a two-digit year is accepted only when it is that year's last two digits; 'Tuần 1' alone (no
dates) is not a period. Anything else returns None and the text is kept as it is.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date

from ..textnorm import fold


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    grain: str                     # day | week | month | quarter | half | year | range

    @property
    def label(self) -> str:
        if self.grain == "month":
            return f"{self.start:%Y-%m}"
        if self.grain == "day":
            return self.start.isoformat()
        return f"{self.start.isoformat()}..{self.end.isoformat()}"


def _month(y: int, m: int) -> Period | None:
    if not 1 <= m <= 12:
        return None
    return Period(date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]), "month")


def _year(text: str, hint: int | None) -> int | None:
    if len(text) == 4:
        return int(text)
    if hint and int(text) == hint % 100:          # '26' with a file of 2026
        return hint
    return None


def _safe(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


_SEP = re.compile(r"[^a-z0-9]+")
_RANGE_FULL = re.compile(r"(\d{1,2}) (\d{1,2}) (\d{4}) (\d{1,2}) (\d{1,2}) (\d{4})")
_RANGE_SHORT = re.compile(r"(?:tuan \d{1,2} )?(\d{1,2}) (\d{1,2}) (\d{1,2}) (\d{1,2})(?!\d)")
_UNTIL = re.compile(r"(?:t|thang) ?(\d{1,2}) den (\d{1,2}) (\d{1,2})")
_MONTH = re.compile(r"(?:^| )(?:t|thang) ?(\d{1,2})(?: (?:nam )?(\d{4}|\d{2}))?(?= |$)")
_YEAR_MONTH = re.compile(r"(?:^| )(\d{4}) (\d{1,2})(?= |$)")
_MONTH_YEAR = re.compile(r"(?:^| )(\d{1,2}) (\d{4}|\d{2})(?= |$)")
_QUARTER = re.compile(r"(?:^| )q ?([1-4]) (\d{4})(?= |$)|(?:^| )(\d{4}) q ?([1-4])(?= |$)")
_HALF = re.compile(r"(?:^| )(\d{4}) ?h([12])(?= |$)")


def normalize(text: object) -> str:
    """Folded words, digits apart from letters: 'Quan1' -> 'quan 1', 'T1-2026' -> 't1 2026'."""
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(text))
    s = _SEP.sub(" ", fold(s)).strip()
    return re.sub(r"(?<=[a-z])(?=\d)(?<!\bt)(?<!thang)|(?<=\d)(?=[a-z])", " ", s)


def extract(text: object, year: int | None = None) -> tuple[Period | None, str]:
    """(period, the rest of the text) for a sheet name, a title or a file name."""
    s = normalize(text)
    if m := _RANGE_FULL.search(s):
        a = _safe(int(m[3]), int(m[2]), int(m[1]))
        b = _safe(int(m[6]), int(m[5]), int(m[4]))
        if a and b and a <= b:
            return Period(a, b, "range"), _restated(_rest(s, m))
    if year and (m := _RANGE_SHORT.search(s)):
        a, b = _safe(year, int(m[2]), int(m[1])), _safe(year, int(m[4]), int(m[3]))
        if a and b and a <= b:
            return Period(a, b, "range"), _restated(_rest(s, m))
    if year and (m := _UNTIL.search(s)):
        p = _month(year, int(m[1]))
        if p and int(m[3]) == int(m[1]):
            end = _safe(year, int(m[1]), int(m[2]))
            if end:
                return Period(p.start, end, "month"), _rest(s, m)
    if m := _QUARTER.search(s):
        q, y = (int(m[1]), int(m[2])) if m[1] else (int(m[4]), int(m[3]))
        return Period(date(y, 3 * q - 2, 1), _month(y, 3 * q).end, "quarter"), _rest(s, m)
    if m := _HALF.search(s):
        y, h = int(m[1]), int(m[2])
        return Period(date(y, 6 * h - 5, 1), _month(y, 6 * h).end, "half"), _rest(s, m)
    if m := _MONTH.search(s):
        y = _year(m[2], year) if m[2] else year
        if y and (p := _month(y, int(m[1]))):
            return p, _rest(s, m)
        return None, s
    if m := _YEAR_MONTH.search(s):
        if p := _month(int(m[1]), int(m[2])):
            return p, _rest(s, m)
    if m := _MONTH_YEAR.search(s):
        y = _year(m[2], year)
        if y and (p := _month(y, int(m[1]))):
            return p, _rest(s, m)
    return None, s


_RESTATED = re.compile(r"(?:^| )(?:tuan \d{1,2}|thang \d{1,2}(?: \d{4})?)(?= |$)")


def _restated(rest: str) -> str:
    """Once a date range is found, the week number and the month written beside it say nothing more."""
    return " ".join(_RESTATED.sub(" ", rest).split())


def _rest(s: str, m: re.Match) -> str:
    return " ".join((s[:m.start()] + " " + s[m.end():]).split())
