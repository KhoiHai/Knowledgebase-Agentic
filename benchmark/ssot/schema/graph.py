"""Step 9a, Schema Graph: each table is a node (columns, primary key), each foreign key an arrow
from the referencing table to the referenced one, with how well it matches."""
from __future__ import annotations

from .model import Table
from .relations import Edge

SAMPLE_SOURCES = 5


def schema_graph(business: str, tables: list[Table], edges: list[Edge], accounting: dict,
                 context: list[dict] | None = None, glossary: dict | None = None,
                 descriptions: dict | None = None, refine: dict | None = None) -> dict:
    context = context or []
    desc = descriptions or {"columns": {}, "tables": {}}
    fks = {(e.table, e.column): e for e in edges}
    nodes = []
    for t in tables:
        cols = []
        for c in t.df.columns:
            info = {"name": c, "type": t.kinds[c], "filled": round(float(t.df[c].notna().mean()), 4) if t.rows else 0}
            if c in t.pk:
                info["pk"] = True
            d = desc["columns"].get(f"{t.name}.{c}") or desc["columns"].get(c)
            if d:
                info["desc"] = d
            if (e := fks.get((t.name, c))) is not None:
                info["fk"] = {"table": e.ref_table, "column": e.ref_column, "row_match": e.row_match}
            cols.append(info)
        nodes.append({"name": t.name, "rows": t.rows, "origin": t.origin, "parent": t.parent,
                      "pk": t.pk or ["_id"], "surrogate_key": not t.pk, "unique_keys": t.unique_keys,
                      "columns": cols, "files": len(t.sources), "sample_sources": t.sources[:SAMPLE_SOURCES],
                      "notes": t.notes, "desc": desc["tables"].get(t.name)})
    rows = sum(e.rows for e in edges)
    summary = {
        **accounting,
        "tables": len(tables),
        "natural_keys": sum(bool(t.pk) for t in tables),
        "relations": len(edges),
        "relations_confirmed": sum(e.confirmed for e in edges),
        "row_match": round(sum(e.row_match * e.rows for e in edges) / rows, 4) if rows else None,
    }
    if refine is not None:
        summary["refine"] = refine
    periods = [c for t in tables for c in t.checks if c.get("context") and "rows" in c]
    summary["context"] = {
        "columns": len(context),
        "resolved": sum(d["certain"] for d in context),
        "unresolved": sum(not d["certain"] for d in context),
        "by_action": {a: sum(d["action"] == a for d in context) for a in ("dropped", "typed", "linked", "named", "kept")},
        "period_rows": sum(c["rows"] for c in periods),
        "period_inside": sum(c["inside"] for c in periods),
        "left": sorted({f"{t.name}.{c}" for t in tables for c in t.df.columns if c.startswith("_") and c != "_source"}),
    }
    balance = accounting["rows_out"] + accounting["deduplicated"] + accounting["superseded"]
    checks = [{"table": "*", "check": "rows in = rows out + deduplicated + superseded",
               "ok": balance == accounting["rows_in"], "detail": f"{accounting['rows_in']} = {balance}"}]
    checks += [c for t in tables for c in t.checks]
    return {"business": business, "summary": summary, "tables": nodes,
            "relations": [e.to_dict() for e in edges], "checks": checks,
            "context": context, "glossary": glossary}
