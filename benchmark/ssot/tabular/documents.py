"""Tables of a SQL-related PDF / DOCX (one full table, see routing/classifier.py).

The parser (parsing/ package) already joins a table cut by page breaks; each table becomes a
RawTable, the document title its caption, the note line (if any) a note.
"""
from __future__ import annotations

from ..textnorm import clean_str
from .header import column_names
from .model import RawTable, TabularResult


def table_width(t: dict) -> int:
    return max((len(r) for r in t["header"] + t["rows"]), default=0)


def _pages(t: dict) -> str:
    pages = sorted({s["page"] for s in t["source"] if s.get("page")})
    if not pages:
        return ""
    return f"page {pages[0]}" if len(pages) == 1 else f"pages {pages[0]}-{pages[-1]}"


def document_tables(d: dict, name: str) -> TabularResult:
    result = TabularResult(tables=[])
    title = next((s["heading"] for s in d["sections"] if s["heading"]), None)
    result.notes = [e["text"] for s in d["sections"] for e in s["elements"] if e["type"] != "table_ref"]
    for ref, t in d["tables"].items():
        width = table_width(t)
        header = [[clean_str(v) for v in h] for h in t["header"]]
        rows = [list(r) + [None] * (width - len(r)) for r in t["rows"]]
        result.tables.append(RawTable(
            name=name, columns=column_names(header, width), rows=rows, header_rows=header,
            caption=t.get("caption") or title, sources=[f"{ref} ({_pages(t)})" if _pages(t) else ref]))
    return result
