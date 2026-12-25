"""Relation Schema Building and Materialization, steps 7-10 of the design.

    7a Table Consolidation   group.py      grouping, path guidance, union deduplication
    7b Context Interpretation context.py   sheet / title / folder -> typed columns or lineage
                             periods.py, describe.py (optional description files: README.md...)
    8a Schema Inference      keys.py, normalize.py, relations.py
                                           primary keys, split / merge, foreign keys
    8b Schema Refinement     refine.py     (optional, --llm) a local model: splits by chance kept
                                           together, table names, descriptions -> overrides.json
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
from .refine import Refiner
from .relations import detect_relations


def build_schema(storage: Path, llm=None, describe: bool = True) -> dict:
    """llm: a ssot.llm.Client for step 8b, or None (only the decisions already in overrides.json).
    describe=False: 8b asks only about the splits (they shape the tables); names and descriptions come
    from earlier answers if any, the others are left for a later build with describe=True."""
    storage = Path(storage)
    refiner = Refiner(storage, llm, describe)
    sources = load_tables(storage)
    tables, accounting = consolidate(sources)                  # 7a
    glossary = load_glossary(storage)
    tables, context = interpret(tables, glossary)              # 7b
    tables = normalize(tables, refiner.judge_split,            # 8a: split, keys, merge (8b: by chance?)
                       workers=getattr(llm, "parallel", 1))
    edges = detect_relations(tables)                           # 8a: foreign keys
    columns, tabs = descriptions(tables, glossary)
    columns, tabs = refiner.name_and_describe(tables, edges, glossary, columns, tabs)   # 8b
    refiner.save()
    graph = schema_graph(storage.name, tables, edges, accounting,   # 9a
                         context=context, glossary=glossary.to_dict() if glossary else None,
                         descriptions={"columns": columns, "tables": tabs},
                         refine=refiner.summary() if (llm or refiner.path.exists()) else None)
    return materialize(tables, edges, graph, storage / "schema")   # 10a


__all__ = ["build_schema"]
