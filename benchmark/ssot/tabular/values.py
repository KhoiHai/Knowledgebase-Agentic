"""Cell values as typed data: Vietnamese numbers ('20.500', '29,000 đ') and mixed date formats.

Columns are typed as a whole: a column becomes int / float / date / timestamp only when nearly all
its values parse, the rest stay text. Code-like columns (Mã..., SĐT, Số HĐ) always stay text so
'0975423319' keeps its leading zero.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time

import pyarrow as pa

from ..config import MAX_ISSUE_SAMPLES, TYPE_CONVERT_MIN_RATIO
from ..textnorm import fold
from .model import Cell, is_blank

_CURRENCY = re.compile(r"\s*(vn[dđ]|đồng|dong|đ|d)\.?\s*$", re.IGNORECASE)
_INT = re.compile(r"[-+]?\d+")
_GROUPED_INT = re.compile(r"[-+]?\d{1,3}(?:([.,])\d{3})(?:\1\d{3})*")         # 1.300.000 / 29,000
_VN_DECIMAL = re.compile(r"[-+]?\d{1,3}(?:\.\d{3})+,\d+")                      # 1.234,5
_US_DECIMAL = re.compile(r"[-+]?\d{1,3}(?:,\d{3})+\.\d+")                      # 1,234.5
_DECIMAL = re.compile(r"[-+]?\d+[.,]\d+")

_YMD = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?")
_DMY = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?")
_WORDS_DMY = re.compile(r"ngay (\d{1,2}) thang (\d{1,2}) nam (\d{4})")

_CODE_COLUMN = re.compile(
    r"^(ma|so hd|so hoa don|so phieu|so ct|so chung tu|sdt|so dien thoai|dien thoai|phone|mst|"
    r"ma so thue|id|code|barcode)\b|\b(id|code|phone|sdt)$")


def is_code_column(name: str) -> bool:
    """Identifier columns stay text even when their values are digits ('0975423319')."""
    return bool(_CODE_COLUMN.search(fold(name).replace("_", " ")))


def parse_number(v: Cell) -> int | float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if not isinstance(v, str):
        return None
    s = _CURRENCY.sub("", v.strip()).replace(" ", "").replace(" ", "")
    if not s:
        return None
    if _INT.fullmatch(s):
        digits = s.lstrip("+-")
        return None if len(digits) > 1 and digits.startswith("0") else int(s)   # leading zero: a code
    if _GROUPED_INT.fullmatch(s):
        return int(re.sub(r"[.,]", "", s))
    if _VN_DECIMAL.fullmatch(s):
        return float(s.replace(".", "").replace(",", "."))
    if _US_DECIMAL.fullmatch(s):
        return float(s.replace(",", ""))
    if _DECIMAL.fullmatch(s):
        return float(s.replace(",", "."))
    return None


def _make(y: str, m: str, d: str, hh: str | None = None, mm: str | None = None, ss: str | None = None):
    try:
        return datetime(int(y), int(m), int(d), int(hh or 0), int(mm or 0), int(ss or 0))
    except ValueError:
        return None


def parse_datetime(v: Cell) -> datetime | None:
    """Day-first, as written in Vietnam: 01/03/2025, 2025/03/01, 'ngày 01 tháng 03 năm 2025'."""
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    if not isinstance(v, str):
        return None
    s = v.strip()
    if m := _YMD.fullmatch(s):
        return _make(m[1], m[2], m[3], m[4], m[5], m[6])
    if m := _DMY.fullmatch(s):
        return _make(m[3], m[2], m[1], m[4], m[5], m[6])
    if m := _WORDS_DMY.fullmatch(fold(s)):
        return _make(m[3], m[2], m[1])
    return None


def as_text(v: Cell) -> str | None:
    if is_blank(v):
        return None
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time() else v.isoformat(sep=" ")
    if isinstance(v, (date, time)):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


@dataclass
class TypedColumn:
    name: str
    array: pa.Array
    kind: str                                       # int | float | date | timestamp | bool | text
    unparsed: int = 0                               # values that did not fit the type (set to null)
    samples: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = {"name": self.name, "type": self.kind}
        if self.unparsed:
            d["unparsed_values"] = {"count": self.unparsed, "samples": self.samples}
        return d


def _convert(values: list[Cell], parse) -> tuple[list, int, list[str]]:
    out, bad, samples = [], 0, []
    for v in values:
        if is_blank(v):
            out.append(None)
            continue
        p = parse(v)
        if p is None:
            bad += 1
            if len(samples) < MAX_ISSUE_SAMPLES:
                samples.append(str(v))
        out.append(p)
    return out, bad, samples


def type_column(name: str, values: list[Cell], text_only: bool = False) -> TypedColumn:
    present = [v for v in values if not is_blank(v)]
    if not present or text_only:
        return TypedColumn(name, pa.array([as_text(v) for v in values], pa.string()), "text")
    if all(isinstance(v, bool) for v in present):
        return TypedColumn(name, pa.array([None if is_blank(v) else v for v in values], pa.bool_()), "bool")

    if not is_code_column(name):
        nums, bad, samples = _convert(values, parse_number)
        if 1 - bad / len(present) >= TYPE_CONVERT_MIN_RATIO:
            if all(isinstance(x, int) or (isinstance(x, float) and x.is_integer()) for x in nums if x is not None):
                return TypedColumn(name, pa.array([None if x is None else int(x) for x in nums], pa.int64()),
                                   "int", bad, samples)
            return TypedColumn(name, pa.array([None if x is None else float(x) for x in nums], pa.float64()),
                               "float", bad, samples)

        dts, bad, samples = _convert(values, parse_datetime)
        if 1 - bad / len(present) >= TYPE_CONVERT_MIN_RATIO:
            if all(x.time() == time() for x in dts if x is not None):
                return TypedColumn(name, pa.array([x.date() if x else None for x in dts], pa.date32()),
                                   "date", bad, samples)
            return TypedColumn(name, pa.array(dts, pa.timestamp("s")), "timestamp", bad, samples)

    return TypedColumn(name, pa.array([as_text(v) for v in values], pa.string()), "text")
