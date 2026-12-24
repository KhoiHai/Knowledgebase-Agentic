"""Cut a sheet into blocks separated by fully empty rows or columns (recursive XY-cut).

This is what splits a "double table" sheet: the order list in A:L and a pivot table placed in
O:V (business_07), or a title line above its table (business_10), become separate blocks.
"""
from __future__ import annotations

from .model import Grid, is_blank


def _runs(filled: list[bool]) -> list[tuple[int, int]]:
    """[start, end) ranges of consecutive True values."""
    runs, start = [], None
    for i, f in enumerate(filled + [False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            runs.append((start, i))
            start = None
    return runs


def split_blocks(grid: Grid) -> list[Grid]:
    if not grid.cells:
        return []
    row_runs = _runs([any(not is_blank(v) for v in row) for row in grid.cells])
    blocks: list[Grid] = []
    for r0, r1 in row_runs:
        band = grid.cells[r0:r1]
        col_runs = _runs([any(not is_blank(row[c]) for row in band) for c in range(grid.n_cols)])
        if len(row_runs) == 1 and len(col_runs) == 1:
            sub = grid.sub(r0, r1, *col_runs[0])
            return [sub] if (r0, r1) == (0, grid.n_rows) and col_runs[0] == (0, grid.n_cols) else split_blocks(sub)
        for c0, c1 in col_runs:
            blocks += split_blocks(grid.sub(r0, r1, c0, c1))
    return sorted(blocks, key=lambda b: (b.row0, b.col0))
