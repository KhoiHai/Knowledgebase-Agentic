"""Decide what each block of a sheet is, and turn data blocks into RawTables.

Roles:
  title   one value per row, above a table: becomes the table's caption
  note    one value per row elsewhere (below a table, alone): kept as text in the manifest
  pivot   an Excel pivot table (labels 'Tổng của ...', 'Nhãn Hàng', 'Row Labels', 'Grand Total'):
          derived from the data, dropped
  data    everything else
"""
from __future__ import annotations

from ..textnorm import clean_str, fold, has_term
from .header import column_names, count_header_rows, title_rows
from .model import DroppedBlock, Grid, RawTable, is_blank

_PIVOT_TERMS = ("tong cua", "dem cua", "trung binh cua", "nhan hang", "nhan cot", "tong cuoi",
                "sum of", "count of", "average of", "row labels", "column labels", "grand total")


def _single_value_rows(block: Grid) -> bool:
    return all(len({v for v in row if not is_blank(v)}) <= 1 for row in block.cells)


def block_role(block: Grid) -> str:
    if _single_value_rows(block):
        return "title_or_note"
    head = fold(" | ".join(block.text_values()[: block.n_cols * 4]))
    if has_term(head, _PIVOT_TERMS):
        return "pivot"
    if block.n_rows < 2:
        return "title_or_note"
    return "data"


def block_to_table(block: Grid, name: str) -> RawTable:
    rows = [list(r) for r in block.cells]
    n_title = title_rows(rows)
    caption = " — ".join(clean_str(next(v for v in r if not is_blank(v))) for r in rows[:n_title]) or None
    rows = rows[n_title:]
    n_header = count_header_rows(rows)
    header = [[clean_str(v) if not is_blank(v) else "" for v in r] for r in rows[:n_header]]
    body = rows[n_header:]
    first_row = block.row0 + n_title + n_header
    meta = [{"_row": first_row + i} for i in range(len(body))]
    if block.sheet is not None:
        meta = [{"_sheet": block.sheet, **m} for m in meta]
    return RawTable(name=name, columns=column_names(header, block.n_cols), rows=body, meta=meta,
                    header_rows=header, caption=caption, sources=[block.loc])


def _preview(block: Grid, n: int = 3) -> str:
    return " | ".join(block.text_values()[:n])[:160]


def sheet_tables(blocks: list[Grid], sheet_name: str) -> tuple[list[RawTable], list[DroppedBlock], list[str]]:
    """Data blocks of one sheet as tables; titles become captions of the table right below them."""
    tables: list[RawTable] = []
    dropped: list[DroppedBlock] = []
    notes: list[str] = []
    pending_title: list[str] = []
    data_blocks = [b for b in blocks if block_role(b) == "data"]
    multi = len(data_blocks) > 1
    for block in blocks:
        role = block_role(block)
        if role == "pivot":
            dropped.append(DroppedBlock(block.loc, "pivot", "pivot table (derived from the data)", _preview(block)))
        elif role == "title_or_note":
            text = " — ".join(dict.fromkeys(block.text_values()))       # merged cells repeat the value
            below = any(b.row0 > block.row0 and b.col0 <= block.col0 + block.n_cols - 1 for b in data_blocks)
            if below:
                pending_title.append(text)
            else:
                notes.append(text)
        else:
            name = sheet_name if not multi else f"{sheet_name}_{len(tables) + 1}"
            t = block_to_table(block, name)
            t.caption = " — ".join(pending_title + ([t.caption] if t.caption else [])) or None
            pending_title = []
            tables.append(t)
    return tables, dropped, notes
