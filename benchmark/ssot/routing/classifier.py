"""SQL-related or SQL-free, for a parsed PDF / DOCX.

Assumption (for now): a document is SQL-related only when it *is* one full table: a title, one
table (cut by pages or not, always the same header) of at least 3 columns, and at most one line
of note. Everything else (reports, handbooks, contracts, guides, vouchers that tell their fields
in sentences) is SQL-free. The decision and its reasons go to inventory.json.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..config import DOC_MAX_HEADINGS, DOC_MAX_PARAGRAPHS, DOC_MIN_TABLE_COLUMNS
from ..tabular import table_width


@dataclass
class Decision:
    route: str                                     # sql | doc
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"route": self.route, "signals": self.reasons}


def classify(d: dict) -> Decision:
    tables = list(d["tables"].values())
    headings = sum(1 for s in d["sections"] if s["heading"])
    paragraphs = sum(1 for s in d["sections"] for e in s["elements"] if e["type"] != "table_ref")
    headers = {tuple(map(tuple, t["header"])) for t in tables}
    narrow = [t for t in tables if table_width(t) < DOC_MIN_TABLE_COLUMNS]

    problems = []
    if not tables:
        problems.append("no table")
    if len(headers) > 1:
        problems.append(f"{len(headers)} different table headers")
    if narrow:
        problems.append(f"{len(narrow)} table(s) under {DOC_MIN_TABLE_COLUMNS} columns")
    if headings > DOC_MAX_HEADINGS:
        problems.append(f"{headings} headings")
    if paragraphs > DOC_MAX_PARAGRAPHS:
        problems.append(f"{paragraphs} paragraphs outside the table")
    if problems:
        return Decision("doc", problems)
    return Decision("sql", [f"one full table of {table_width(tables[0])} columns"])
