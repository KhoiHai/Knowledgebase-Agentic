"""Data structures that flow through the tabular (SQL-related) branch.

    source file --readers--> Grid --segment--> Grid blocks --blocks--> RawTable --clean--> RawTable
    pdf/docx    --documents------------------------------------------> RawTable --clean--> RawTable
    RawTable[] --consolidate--> RawTable[] --writer--> parquet + manifest
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime

from openpyxl.utils import get_column_letter

Cell = None | str | int | float | bool | date | datetime


def is_blank(v: Cell) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


@dataclass
class Grid:
    """A rectangular area of cells: a whole sheet / CSV, or a block cut from it."""
    sheet: str | None                      # None for CSV
    cells: list[list[Cell]]
    row0: int = 1                          # 1-based position of cells[0][0] in the source
    col0: int = 1

    @property
    def n_rows(self) -> int:
        return len(self.cells)

    @property
    def n_cols(self) -> int:
        return len(self.cells[0]) if self.cells else 0

    def sub(self, r0: int, r1: int, c0: int, c1: int) -> Grid:
        """Block of rows r0..r1-1 and columns c0..c1-1 (indices relative to this grid)."""
        return Grid(self.sheet, [row[c0:c1] for row in self.cells[r0:r1]], self.row0 + r0, self.col0 + c0)

    @property
    def loc(self) -> str:
        """Excel-style address of the area: 'Sheet1'!A1:F20 (CSV: rows 1-20)."""
        if not self.cells:
            return ""
        if self.sheet is None:
            return f"rows {self.row0}-{self.row0 + self.n_rows - 1}"
        a = f"{get_column_letter(self.col0)}{self.row0}"
        b = f"{get_column_letter(self.col0 + self.n_cols - 1)}{self.row0 + self.n_rows - 1}"
        return f"'{self.sheet}'!{a}:{b}"

    def text_values(self) -> list[str]:
        return [v.strip() for row in self.cells for v in row if isinstance(v, str) and v.strip()]


@dataclass
class RawTable:
    """One table on its way to parquet.

    columns/rows hold the table's own data. context holds values that describe the rows but sit
    outside the table (invoice number above an invoice's line items, the group header of a
    "bảng kê"); meta holds provenance (_sheet, _row). Both are per-row dicts so that tables with
    different context can still be concatenated.
    """
    name: str
    columns: list[str]
    rows: list[list[Cell]]
    context: list[dict[str, Cell]] = field(default_factory=list)
    meta: list[dict[str, Cell]] = field(default_factory=list)
    header_rows: list[list[str]] = field(default_factory=list)   # header as found (multi-tier)
    caption: str | None = None
    sources: list[str] = field(default_factory=list)              # "'Sheet1'!A3:K430", "page 2", ...
    notes: list[str] = field(default_factory=list)                # text found around the table
    dropped_rows: Counter = field(default_factory=Counter)        # reason -> count

    def __post_init__(self) -> None:
        if not self.context:
            self.context = [{} for _ in self.rows]
        if not self.meta:
            self.meta = [{} for _ in self.rows]

    def keep_rows(self, keep: list[bool], reason: str) -> None:
        """Drop the rows whose flag is False, counting them under reason."""
        self.dropped_rows[reason] += keep.count(False)
        if self.dropped_rows[reason] == 0:
            del self.dropped_rows[reason]
        self.rows = [r for r, k in zip(self.rows, keep) if k]
        self.context = [r for r, k in zip(self.context, keep) if k]
        self.meta = [r for r, k in zip(self.meta, keep) if k]


@dataclass
class DroppedBlock:
    """A region that is not exported, with the reason (pivot, title, summary...)."""
    source: str
    role: str
    reason: str
    preview: str = ""

    def to_dict(self) -> dict:
        return {"source": self.source, "role": self.role, "reason": self.reason, "preview": self.preview}


@dataclass
class TabularResult:
    tables: list[RawTable]
    dropped: list[DroppedBlock] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
