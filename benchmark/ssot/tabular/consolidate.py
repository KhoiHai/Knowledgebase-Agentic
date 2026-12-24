"""File-level decisions over all the tables of one file.

drop_summaries  a small aggregate table next to a detail table of the same file (sheet 'Tổng hợp'
                with one row per month, business_10) repeats data that is already there: dropped.
merge_same_schema  tables of one file with the same columns are one table split for reading
                (one sheet per month or week, one table per invoice in a 'bảng kê'): concatenated,
                with what told them apart (sheet, title, group header) kept as columns.
"""
from __future__ import annotations

from ..config import SUMMARY_MAX_SIZE_RATIO
from ..textnorm import fold, has_term
from .model import DroppedBlock, RawTable
from .values import is_code_column

_SUMMARY_TERMS = ("tong hop", "summary", "bao cao", "thong ke", "dashboard", "report", "pivot")


def _has_code_column(t: RawTable) -> bool:
    return any(is_code_column(c) for c in t.columns)


def drop_summaries(tables: list[RawTable]) -> tuple[list[RawTable], list[DroppedBlock]]:
    if len(tables) < 2:
        return tables, []
    detail = max(tables, key=lambda t: len(t.rows))
    keep, dropped = [], []
    for t in tables:
        label = fold(" ".join([t.name, t.caption or ""] + [str(m.get("_sheet", "")) for m in t.meta[:1]]))
        small = len(t.rows) <= SUMMARY_MAX_SIZE_RATIO * len(detail.rows)
        if t is not detail and small and not _has_code_column(t) and (has_term(label, _SUMMARY_TERMS)
                                                                       or t.dropped_rows.get("total")):
            dropped.append(DroppedBlock(", ".join(t.sources), "summary",
                                        f"aggregate of the detail table '{detail.name}'", t.caption or t.name))
        else:
            keep.append(t)
    return keep, dropped


def _signature(t: RawTable) -> tuple[str, ...]:
    return tuple(fold(c) for c in t.columns)


def _concat(parts: list[RawTable], name: str) -> RawTable:
    first = parts[0]
    captions = {p.caption for p in parts}
    merged = RawTable(name=name, columns=list(first.columns), rows=[], context=[], meta=[],
                      header_rows=first.header_rows, caption=first.caption if len(captions) == 1 else None)
    for p in parts:
        merged.rows += p.rows
        title = {"_title": p.caption} if len(captions) > 1 and p.caption else {}
        merged.context += [{**title, **c} for c in p.context]
        merged.meta += p.meta
        merged.sources += p.sources
        merged.notes += [n for n in p.notes if n not in merged.notes]
        merged.dropped_rows.update(p.dropped_rows)
    return merged


def merge_same_schema(tables: list[RawTable], file_stem: str) -> list[RawTable]:
    groups: dict[tuple[str, ...], list[RawTable]] = {}
    for t in tables:
        groups.setdefault(_signature(t), []).append(t)
    out = []
    for parts in groups.values():
        if len(parts) == 1:
            out.append(parts[0])
        else:
            out.append(_concat(parts, name=file_stem if len(groups) == 1 else parts[0].name))
    return out
