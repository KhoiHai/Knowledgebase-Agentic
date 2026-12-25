"""Text branch (8b Chunking): document.json of each SQL-free file -> chunks for search.
table_chunks: the rows of every spreadsheet as text ("Order: SO25-001 · Qty: 1500"), kept apart
(dp_sheet_text): only for the search to find a code or a name in a spreadsheet; not for embedding.

One chunk per section, split at paragraph boundaries when a section is long; a table is never
cut (it goes whole into a chunk, as Markdown). Every chunk starts with its section path
("Chính sách > Đổi trả") so that it still makes sense on its own.

Embedding (9b) is not done here yet: the chunks get a keyword (full-text) index in the
destination, the vector column comes later.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

MAX_CHARS = 1200


@dataclass
class Chunk:
    file: str            # source path, relative to the source root
    section: str         # heading path
    page: int | None
    index: int           # position of the chunk in its file
    text: str


def _cell(v) -> str:
    return "" if v is None else str(v).replace("|", "/").replace("\n", " ").strip()


def _table_md(t: dict) -> str:
    rows = [list(map(_cell, r)) for r in t.get("header", []) + t.get("rows", [])]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    n_head = max(1, len(t.get("header", [])))
    lines = ["| " + " | ".join(r) + " |" for r in rows]
    lines.insert(n_head, "|" + "---|" * width)
    caption = f"{t['caption']}\n" if t.get("caption") else ""
    return caption + "\n".join(lines)


def file_chunks(doc: dict, rel_path: str) -> list[Chunk]:
    out: list[Chunk] = []
    tables = doc.get("tables", {})
    for s in doc.get("sections", []):
        path = " > ".join(p for p in (s.get("path") or []) if p) or (s.get("heading") or "")
        blocks: list[str] = []
        for e in s.get("elements", []):
            if e.get("type") == "table_ref":
                md = _table_md(tables.get(e.get("ref"), {}))
                if md:
                    blocks.append(md)
            elif e.get("text"):
                blocks.append(("- " if e.get("type") == "list_item" else "") + e["text"].strip())
        current: list[str] = []
        size = 0

        def flush() -> None:
            nonlocal current, size
            if current:
                body = "\n\n".join(current)
                out.append(Chunk(rel_path, path, s.get("page"), len(out),
                                 (f"{path}\n\n" if path else "") + body))
            current, size = [], 0

        for b in blocks:
            if size and size + len(b) > MAX_CHARS:
                flush()
            current.append(b)
            size += len(b)
        flush()
    return out


def storage_chunks(storage: Path, inventory: dict) -> list[Chunk]:
    """Chunks of every document parsed in steps 1-6 (storage/docs/**/document.json)."""
    out: list[Chunk] = []
    for rec in inventory.get("files", []):
        if rec.get("route") != "doc" or rec.get("status") != "parsed":
            continue
        doc_json = next((storage / o for o in rec.get("outputs", []) if o.endswith("document.json")), None)
        if doc_json and doc_json.exists():
            out += file_chunks(json.loads(doc_json.read_text(encoding="utf-8")), rec["rel_path"])
    return out


TABLE_ROWS_MAX = 20000          # rows of one file put in the search index


def _value(v) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).replace("\n", " ").strip()


def table_chunks(storage: Path, inventory: dict) -> list[Chunk]:
    """Chunks of the tables parsed from each file of the SQL branch (storage/sql/**/*.parquet), as they
    were in the file: its own column names, one line per row, a few hundred rows per chunk."""
    import pyarrow.parquet as pq
    out: list[Chunk] = []
    for rec in inventory.get("files", []):
        if rec.get("route") != "sql" or rec.get("status") != "parsed":
            continue
        n = 0
        for o in rec.get("outputs", []):
            if not o.endswith(".parquet") or not (storage / o).exists():
                continue
            table = pq.read_table(storage / o)
            cols = [c for c in table.column_names if not c.startswith("_") or c == "_sheet"]
            data = table.select(cols).slice(0, TABLE_ROWS_MAX).to_pylist()
            name = Path(o).stem
            current, size = [], 0
            for row in data:
                sheet = row.pop("_sheet", None)
                line = " · ".join(f"{k}: {v}" for k, v in ((k, _value(v)) for k, v in row.items()) if v)
                if not line:
                    continue
                if size and size + len(line) > MAX_CHARS:
                    out.append(Chunk(rec["rel_path"], name, None, n, name + "\n" + "\n".join(current)))
                    n += 1
                    current, size = [], 0
                current.append((f"[{sheet}] " if sheet else "") + line)
                size += len(line)
            if current:
                out.append(Chunk(rec["rel_path"], name, None, n, name + "\n" + "\n".join(current)))
                n += 1
    return out
