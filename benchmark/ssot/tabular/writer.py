"""Step 6 for SQL-related files: one parquet per table plus a manifest.json per source file.

Column order: context (fields from around the table), the table's own columns, provenance
(_sheet, _row). Column roles and types are in the manifest and in the parquet schema metadata.
"""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from ..textnorm import slug
from .header import dedupe
from .model import RawTable, TabularResult
from .values import TypedColumn, type_column


def _ordered_keys(dicts: list[dict]) -> list[str]:
    return list(dict.fromkeys(k for d in dicts for k in d))


def to_arrow(t: RawTable) -> tuple[pa.Table, list[dict]]:
    ctx_keys, meta_keys = _ordered_keys(t.context), _ordered_keys(t.meta)
    names = dedupe(ctx_keys + t.columns + meta_keys)
    roles = ["context"] * len(ctx_keys) + ["data"] * len(t.columns) + ["provenance"] * len(meta_keys)
    values = ([[c.get(k) for c in t.context] for k in ctx_keys]
              + [[r[j] for r in t.rows] for j in range(len(t.columns))]
              + [[m.get(k) for m in t.meta] for k in meta_keys])
    typed: list[TypedColumn] = [type_column(n, v, text_only=(role == "provenance" and n != "_row"))
                                for n, v, role in zip(names, values, roles)]
    header_paths = [[]] * len(ctx_keys) + [[h[j] for h in t.header_rows if j < len(h) and h[j]]
                                           for j in range(len(t.columns))] + [[]] * len(meta_keys)
    columns = []
    for col, role, path in zip(typed, roles, header_paths):
        info = {**col.to_dict(), "role": role}
        if len(path) > 1:
            info["header_path"] = path
        columns.append(info)
    table = pa.table([c.array for c in typed], names=names)
    return table.replace_schema_metadata({"ssot": json.dumps({"columns": columns}, ensure_ascii=False)}), columns


def write_tables(result: TabularResult, out_dir: Path, source: dict) -> tuple[list[Path], dict]:
    """Write the tables and the manifest; returns written files and the manifest."""
    written, entries, used = [], [], set()
    for t in result.tables:
        base = name = slug(t.name)
        k = 1
        while name in used:
            k += 1
            name = f"{base}_{k}"
        used.add(name)
        table, columns = to_arrow(t)
        path = out_dir / f"{name}.parquet"
        pq.write_table(table, path, compression="zstd")
        written.append(path)
        entry = {"table": name, "file": path.name, "rows": table.num_rows, "columns": columns,
                 "sources": t.sources}
        if t.caption:
            entry["caption"] = t.caption
        if t.dropped_rows:
            entry["dropped_rows"] = dict(t.dropped_rows)
        if t.notes:
            entry["notes"] = t.notes
        entries.append(entry)
    manifest = {"source": source, "tables": entries}
    if result.dropped:
        manifest["dropped_blocks"] = [b.to_dict() for b in result.dropped]
    if result.notes:
        manifest["notes"] = result.notes
    path = out_dir / "manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    written.append(path)
    return written, manifest
