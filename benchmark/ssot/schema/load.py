"""Read the SQL-related output of steps 1-6: every parquet table with its manifest entry."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .model import Table


def _kind(t: pa.DataType) -> str:
    if pa.types.is_integer(t):
        return "int"
    if pa.types.is_floating(t):
        return "float"
    if pa.types.is_date(t):
        return "date"
    if pa.types.is_timestamp(t):
        return "datetime"
    if pa.types.is_boolean(t):
        return "bool"
    return "text"


def _to_pandas(table: pa.Table) -> pd.DataFrame:
    df = table.to_pandas(types_mapper={pa.int64(): pd.Int64Dtype()}.get)
    for f in table.schema:
        if pa.types.is_date(f.type):
            df[f.name] = pd.to_datetime(df[f.name])
    return df


def load_tables(storage: Path) -> list[tuple[Table, dict]]:
    """(table, source info) for each parquet of storage/<business>/sql; _row dropped, _sheet kept
    (a sheet per month or per branch is information: step 7b, context.py, reads it)."""
    out = []
    for manifest in sorted((storage / "sql").rglob("manifest.json")):
        m = json.loads(manifest.read_text(encoding="utf-8"))
        for entry in m["tables"]:
            keep = [c["name"] for c in entry["columns"] if c["role"] != "provenance" or c["name"] == "_sheet"]
            arrow = pq.read_table(manifest.parent / entry["file"], columns=keep)
            t = Table(name=entry["table"], df=_to_pandas(arrow),
                      kinds={f.name: _kind(f.type) for f in arrow.schema}, sources=[m["source"]["path"]])
            out.append((t, m["source"]))
    return out
