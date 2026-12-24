"""Relation Schema Building and Materialization, steps 7-10 of the design.

    7a Table Consolidation   group.py      grouping, path guidance, union deduplication
    7b Context Interpretation context.py   sheet / title / folder -> typed columns or lineage
                             periods.py, describe.py (optional description files: README.md...)
    8a Schema Inference      keys.py, normalize.py, relations.py
                                           primary keys, split / merge, foreign keys
    9a Schema Graph          graph.py      tables as nodes, foreign keys as arrows
    10a Materialization      materialize.py
                                           review & validation, DDL, DuckDB load, catalog

Input: storage/<business>/sql (steps 1-6). Output: storage/<business>/schema/.
"""
from __future__ import annotations

from pathlib import Path

from .context import descriptions, interpret
from .describe import load_glossary
from .graph import schema_graph
from .group import consolidate
from .load import load_tables
from .materialize import materialize
from .normalize import normalize
from .relations import detect_relations


def build_schema(storage: Path) -> dict:
    storage = Path(storage)
    sources = load_tables(storage)
    tables, accounting = consolidate(sources)                  # 7a
    glossary = load_glossary(storage)
    tables, context = interpret(tables, glossary)              # 7b
    tables = normalize(tables)                                 # 8a: split, keys, merge
    edges = detect_relations(tables)                           # 8a: foreign keys
    columns, tabs = descriptions(tables, glossary)
    graph = schema_graph(storage.name, tables, edges, accounting,   # 9a
                         context=context, glossary=glossary.to_dict() if glossary else None,
                         descriptions={"columns": columns, "tables": tabs})
    return materialize(tables, edges, graph, storage / "schema")   # 10a


__all__ = ["build_schema"]
