"""Excel and CSV files to Grids of native cell values.

Excel: values as cached by Excel (data_only), hidden sheets skipped, merged ranges filled with
their top-left value (a merged "Ngày" cell spanning a day's rows applies to every row).
CSV: encoding and delimiter are detected; every cell stays text until typing.
"""
from __future__ import annotations

import csv
import io
import warnings
from datetime import time
from pathlib import Path

import openpyxl

from .model import Cell, DroppedBlock, Grid, is_blank

_ENCODINGS = ("utf-8-sig", "utf-16", "cp1258", "cp1252", "latin-1")


def _normalize(v: Cell) -> Cell:
    if isinstance(v, str):
        v = v.strip()
        return v or None
    if isinstance(v, time):
        return v.isoformat()
    return v


def _trim(cells: list[list[Cell]]) -> list[list[Cell]]:
    """Drop trailing empty rows and columns (sheets often report a larger used range)."""
    while cells and all(is_blank(v) for v in cells[-1]):
        cells.pop()
    width = max((i + 1 for row in cells for i, v in enumerate(row) if not is_blank(v)), default=0)
    return [row[:width] + [None] * (width - len(row)) for row in cells]


def read_workbook(path: Path) -> tuple[list[Grid], list[DroppedBlock]]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")                      # openpyxl warns on unknown extensions
        wb = openpyxl.load_workbook(path, data_only=True)
    grids, dropped = [], []
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            dropped.append(DroppedBlock(f"'{ws.title}'", "hidden_sheet", "sheet is hidden"))
            continue
        cells = [[_normalize(v) for v in row] for row in ws.iter_rows(values_only=True)]
        for rng in ws.merged_cells.ranges:
            top = cells[rng.min_row - 1][rng.min_col - 1] if rng.min_row <= len(cells) else None
            for r in range(rng.min_row - 1, min(rng.max_row, len(cells))):
                for c in range(rng.min_col - 1, min(rng.max_col, len(cells[r]))):
                    cells[r][c] = top
        cells = _trim(cells)
        if cells:
            grids.append(Grid(ws.title, cells))
        else:
            dropped.append(DroppedBlock(f"'{ws.title}'", "empty_sheet", "sheet has no values"))
    wb.close()
    return grids, dropped


def _decode(raw: bytes) -> str:
    for enc in _ENCODINGS:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_csv(path: Path) -> Grid:
    text = _decode(path.read_bytes())
    sample = text[:20000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if path.suffix.lower() == ".tsv" else csv.excel
    rows = [[_normalize(v) for v in row] for row in csv.reader(io.StringIO(text), dialect)]
    width = max((len(r) for r in rows), default=0)
    return Grid(None, _trim([r + [None] * (width - len(r)) for r in rows]))
