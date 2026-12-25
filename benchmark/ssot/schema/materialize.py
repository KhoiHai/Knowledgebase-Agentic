"""Step 10a, Materialization: Schema Review & Validation -> DDL Generation -> Loading & Catalog.

- tables without a natural key get a surrogate _id;
- confirmed foreign keys (every row matches) become REFERENCES constraints, the others stay as
  commented candidates in the DDL; a referenced column that is not the primary key gets UNIQUE;
  a confirmed key closing a cycle (b19: catalog <-> products by old / new code) stays a comment;
- tables are created in dependency order and loaded into DuckDB, which enforces the keys: a load
  that breaks a constraint is a failed check, retried without the constraints;
- every table is also written as parquet, and catalog.json registers it all.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .model import Table
from .relations import Edge

SQL_TYPES = {"text": "VARCHAR", "int": "BIGINT", "float": "DOUBLE", "date": "DATE",
             "datetime": "TIMESTAMP", "bool": "BOOLEAN"}
SURROGATE = "_id"


def _run(db: duckdb.DuckDBPyConnection, sql: str) -> list:
    return db.execute(sql).fetchall()                  # DuckDB wants every result consumed


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _order(tables: list[Table], edges: list[Edge]) -> list[Table]:
    """Tables referenced by a constraint first (Kahn); a cycle is cut at one edge."""
    deps = {t.name: {e.ref_table for e in edges if e.table == t.name and e.ref_table != t.name and e.confirmed}
            for t in tables}
    out, placed = [], set()
    while len(out) < len(tables):
        ready = [t for t in tables if t.name not in placed and deps[t.name] <= placed]
        if not ready:                    # a cycle: cut it at the table with the fewest missing parents, most awaited
            waiting = [u for u in tables if u.name not in placed]
            ready = [min(waiting, key=lambda t: (len(deps[t.name] - placed),
                                                 -sum(t.name in deps[u.name] for u in waiting)))]
        for t in ready:
            out.append(t)
            placed.add(t.name)
    return out


def _ddl(t: Table, enforced: list[Edge], others: list[Edge], unique: set[str], with_constraints: bool) -> str:
    lines = [f"  {_q(c)} {SQL_TYPES[t.kinds[c]]}" for c in t.df.columns]
    pk = t.pk or [SURROGATE]
    if with_constraints:
        lines.append(f"  PRIMARY KEY ({', '.join(map(_q, pk))})")
        lines += [f"  UNIQUE ({_q(c)})" for c in sorted(unique) if [c] != pk]
        lines += [f"  FOREIGN KEY ({_q(e.column)}) REFERENCES {_q(e.ref_table)} ({_q(e.ref_column)})"
                  for e in enforced]
    comments = [f"-- FK {e.column} -> {e.ref_table}.{e.ref_column}: {e.row_match:.1%} of rows match, "
                + ("not enforced (cycle)" if e.confirmed else "candidate") for e in others]
    return "\n".join(comments + [f"CREATE TABLE {_q(t.name)} (\n" + ",\n".join(lines) + "\n);"])


def _comments(node: dict) -> list[str]:
    """COMMENT ON statements for the descriptions found in the description files."""
    def lit(text: str) -> str:
        return "'" + text.replace("'", "''") + "'"
    out = [f"COMMENT ON TABLE {_q(node['name'])} IS {lit(node['desc'])};"] if node.get("desc") else []
    out += [f"COMMENT ON COLUMN {_q(node['name'])}.{_q(c['name'])} IS {lit(c['desc'])};"
            for c in node["columns"] if c.get("desc")]
    return out


def _with_surrogate(t: Table) -> None:
    if not t.pk and SURROGATE not in t.df:
        t.df.insert(0, SURROGATE, pd.array(range(1, t.rows + 1), dtype="Int64"))
        t.kinds = {SURROGATE: "int", **t.kinds}


def _arrow(t: Table) -> pa.Table:
    cols = {}
    for c in t.df.columns:
        s, kind = t.df[c], t.kinds[c]
        if kind == "date":
            cols[c] = pa.array(pd.to_datetime(s).dt.date, type=pa.date32())
        elif kind == "int":
            cols[c] = pa.array(s.astype("Int64"), type=pa.int64())
        elif kind == "float":
            cols[c] = pa.array(s.astype("float64"), type=pa.float64())
        elif kind == "datetime":
            cols[c] = pa.array(pd.to_datetime(s), type=pa.timestamp("us"))
        else:
            cols[c] = pa.array(s.astype("string").astype(object).where(s.notna(), None), type=pa.string())
    return pa.table(cols)


def materialize(tables: list[Table], edges: list[Edge], graph: dict, out_dir: Path) -> dict:
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "tables").mkdir(parents=True)
    nodes = {n["name"]: n for n in graph["tables"]}
    for t in tables:
        _with_surrogate(t)
        node = nodes.get(t.name)
        if node is not None and not t.pk and not any(c["name"] == SURROGATE for c in node["columns"]):
            # graph.json was built before the surrogate existed: declare it, so that every reader of
            # the graph (catalog, destination writers) creates the column its primary key names
            node["columns"].insert(0, {"name": SURROGATE, "type": "int", "filled": 1.0, "pk": True})
    referenced = {}
    for e in edges:
        if e.confirmed:
            referenced.setdefault(e.ref_table, set()).add(e.ref_column)

    checks, ddl_parts, created = graph.get("checks", []), [], set()
    enforced_edges: set[int] = set()
    db = duckdb.connect(str(out_dir / "warehouse.duckdb"))
    try:
        for t in _order(tables, edges):
            data = _arrow(t)
            pq.write_table(data, out_dir / "tables" / f"{t.name}.parquet", compression="zstd")
            mine = [e for e in edges if e.table == t.name]
            enforced = [e for e in mine if e.confirmed and (e.ref_table in created or e.ref_table == t.name)]
            others = [e for e in mine if e not in enforced]
            ddl = _ddl(t, enforced, others, referenced.get(t.name, set()), with_constraints=True)
            db.register("_data", data)
            try:
                _run(db, ddl)
                _run(db, f"INSERT INTO {_q(t.name)} SELECT * FROM _data")
                checks.append({"table": t.name, "check": "keys enforced by the database", "ok": True})
                enforced_edges.update(id(e) for e in enforced)
            except duckdb.Error as exc:
                _run(db, f"DROP TABLE IF EXISTS {_q(t.name)}")
                ddl = _ddl(t, [], mine, set(), with_constraints=False)
                _run(db, ddl)
                _run(db, f"INSERT INTO {_q(t.name)} SELECT * FROM _data")
                checks.append({"table": t.name, "check": "keys enforced by the database", "ok": False,
                               "detail": str(exc).splitlines()[0][:300]})
            finally:
                db.unregister("_data")
            node = next(n for n in graph["tables"] if n["name"] == t.name)
            for sql in _comments(node):
                _run(db, sql)
                ddl += "\n" + sql
            ddl_parts.append(ddl)
            created.add(t.name)
            loaded = _run(db, f"SELECT count(*) FROM {_q(t.name)}")[0][0]
            checks.append({"table": t.name, "check": "rows loaded", "ok": loaded == t.rows,
                           "detail": f"{loaded}/{t.rows}"})
    finally:
        db.close()

    (out_dir / "schema.sql").write_text("\n\n".join(ddl_parts) + "\n", encoding="utf-8")
    for rel, e in zip(graph["relations"], edges):
        rel["enforced"] = id(e) in enforced_edges
    graph["checks"] = checks
    graph["summary"]["checks_passed"] = sum(c["ok"] for c in checks)
    graph["summary"]["checks"] = len(checks)
    (out_dir / "graph.json").write_text(json.dumps(graph, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    catalog = {
        "business": graph["business"],
        "database": "warehouse.duckdb",
        "ddl": "schema.sql",
        "tables": [{"name": n["name"], "parquet": f"tables/{n['name']}.parquet", "rows": n["rows"],
                    "primary_key": n["pk"], "columns": [{"name": c["name"], "type": c["type"], **({"description": c["desc"]} if c.get("desc") else {})}
                                for c in n["columns"]],
                    **({"description": n["desc"]} if n.get("desc") else {}),
                    "references": [{"column": c["name"], **c["fk"]} for c in n["columns"] if "fk" in c],
                    "files": n["files"]} for n in graph["tables"]],
    }
    (out_dir / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
    return graph
