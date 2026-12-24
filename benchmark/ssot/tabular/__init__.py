"""SQL-related branch: any source file -> clean record tables -> parquet."""
from __future__ import annotations

from pathlib import Path

from .blocks import sheet_tables
from .clean import clean_table
from .consolidate import drop_summaries, merge_same_schema
from .documents import document_tables, table_width
from .model import RawTable, TabularResult
from .readers import read_csv, read_workbook
from .segment import split_blocks
from .writer import write_tables

__all__ = ["TabularResult", "from_csv", "from_document", "from_workbook", "table_width", "write_tables"]


def _finish(result: TabularResult, name: str, summaries: bool) -> TabularResult:
    tables: list[RawTable] = [clean_table(t) for t in result.tables]
    tables = [t for t in tables if t.rows]
    if summaries:
        tables, dropped = drop_summaries(tables)
        result.dropped += dropped
    result.tables = merge_same_schema(tables, name)
    return result


def from_workbook(path: Path, name: str) -> TabularResult:
    grids, dropped = read_workbook(path)
    result = TabularResult(tables=[], dropped=dropped)
    for grid in grids:
        tables, sheet_dropped, notes = sheet_tables(split_blocks(grid), grid.sheet or name)
        result.tables += tables
        result.dropped += sheet_dropped
        result.notes += [f"'{grid.sheet}': {n}" for n in notes]
    return _finish(result, name, summaries=True)


def from_csv(path: Path, name: str) -> TabularResult:
    grid = read_csv(path)
    tables, dropped, notes = sheet_tables(split_blocks(grid), name)
    return _finish(TabularResult(tables=tables, dropped=dropped, notes=notes), name, summaries=True)


def from_document(parsed: dict, name: str) -> TabularResult:
    return _finish(document_tables(parsed, name), name, summaries=False)
