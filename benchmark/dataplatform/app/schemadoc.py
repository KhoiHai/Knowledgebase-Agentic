"""The schema as Markdown: one document per SSOT table, for people to read and for agents to search.

    docs = build(storage)                # {table: markdown}, from storage/schema/graph.json + the tables
    text = joined(docs, business)        # one schema.md

Each document holds what a question about the data needs to find the table and to write SQL on it:
name, description, rows, primary key, columns (type, key, foreign key, description, sample values),
the tables that point to it, where it comes from. A description not written yet (step 8b runs after the
schema is shown) is marked "chưa có mô tả": the documents are written again when it is done.

Written by destination.py in dp_schema_docs (one row per table, with the same keyword index as the
chunks) and, for SQLite, next to the database as schema.md.
"""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow.parquet as pq

SAMPLES = 3
PENDING = "_(chưa có mô tả)_"
_ORIGIN = {"file": "từ một file", "union": "gộp từ nhiều file cùng cấu trúc", "split": "tách từ bảng",
           "merge": "tách rồi gộp với danh mục"}


def _cell(v) -> str:
    s = "" if v is None else str(v)
    s = s.replace("|", "/").replace("\n", " ").strip()
    return s if len(s) <= 40 else s[:39] + "…"


def _samples(path: Path) -> dict[str, str]:
    """A few distinct values of every column."""
    if not path.exists():
        return {}
    t = pq.read_table(path)
    out = {}
    for name, col in zip(t.column_names, t.columns):
        seen: list[str] = []
        for v in col.to_pylist():
            s = _cell(v)
            if s and s not in seen:
                seen.append(s)
                if len(seen) == SAMPLES:
                    break
        out[name] = ", ".join(seen)
    return out


def table_doc(node: dict, incoming: list[dict], samples: dict[str, str]) -> str:
    name = node["name"]
    origin = _ORIGIN.get(node.get("origin"), node.get("origin") or "")
    if node.get("origin") in ("split", "merge") and node.get("parent"):
        origin += f" `{node['parent']}`"
    lines = [f"## {name}", "", node.get("desc") or PENDING, "",
             f"- Số dòng: {node.get('rows', 0):,}".replace(",", "."),
             f"- Khoá chính: {', '.join(f'`{c}`' for c in node.get('pk', [])) or '(không có)'}",
             f"- Nguồn: {origin} · {node.get('files', 0)} file"]
    lines += ["", "| Cột | Kiểu | Khoá | Mô tả | Ví dụ |", "|---|---|---|---|---|"]
    for c in node["columns"]:
        if c["name"].startswith("_") and c["name"] != "_path_folder":
            continue
        key = []
        if c.get("pk"):
            key.append("khoá chính")
        if fk := c.get("fk"):
            key.append(f"→ {fk['table']}.{fk['column']}")
        lines.append(f"| {_cell(c['name'])} | {c['type']} | {', '.join(key)} | {_cell(c.get('desc') or '')} | "
                     f"{samples.get(c['name'], '')} |")
    if incoming:
        lines += ["", "Các bảng trỏ tới bảng này: " + ", ".join(f"`{r['table']}.{r['column']}`" for r in incoming)]
    return "\n".join(lines) + "\n"


def build(storage: Path) -> dict[str, str]:
    schema = Path(storage) / "schema"
    gp = schema / "graph.json"
    if not gp.exists():
        return {}
    g = json.loads(gp.read_text(encoding="utf-8"))
    docs = {}
    for node in g["tables"]:
        incoming = [r for r in g.get("relations", []) if r.get("ref_table") == node["name"] and r.get("enforced")]
        docs[node["name"]] = table_doc(node, incoming, _samples(schema / "tables" / f"{node['name']}.parquet"))
    return docs


def described(doc: str) -> bool:
    return PENDING not in doc.split("\n", 3)[2]


def joined(docs: dict[str, str], business: str = "") -> str:
    head = ["# Schema SSOT", "", (f"Lượt chạy {business} · " if business else "")
            + f"{len(docs)} bảng · {sum(map(described, docs.values()))} bảng có mô tả.", "", ""]
    return "\n".join(head) + "\n".join(docs.values())
