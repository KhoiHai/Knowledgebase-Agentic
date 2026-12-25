"""Destination: the customer's database, where the results are written.

PostgreSQL is the real case (the customer gives server, port, database, user, password).
SQLite (one file on this machine) is there only so the demo runs without installing a server.

What is written (everything in one PostgreSQL schema, default "dataplatform"):
  <ssot tables>     the relational SSOT of steps 7-10: one table per entity, PRIMARY KEY,
                    FOREIGN KEY for the relations that match on every row
  dp_files          every source file: path, format, route (sql | doc), status, error
  dp_raw            every source file as it was downloaded (written first, before parsing: raw.py)
  dp_chunks         text chunks of the documents (PDF, Word, text): for the search, embedding, agents;
                    `folded` = the text without accents, with a keyword (full-text) index on it;
                    vectors (embedding) are not computed yet
  dp_sheet_text     the rows of the spreadsheets as text, only so that the search finds a file by a
                    word in it (their data is in the SSOT tables); same columns and index
  dp_catalog        the descriptions of the SSOT tables and columns, one row each (PostgreSQL: COMMENT ON)
  dp_schema_docs    the schema as Markdown, one document per SSOT table (schemadoc.py): description,
                    keys, columns, samples, relations; same columns and index as dp_chunks, for the
                    search and the agents. SQLite: also schema.md next to the database file

Tables of a previous run with the same names are replaced; nothing else in the database is touched.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pyarrow.parquet as pq

from . import schemadoc
from .chunks import Chunk
from .paths import APP_DIR

PG_TYPES = {"text": "TEXT", "int": "BIGINT", "float": "DOUBLE PRECISION", "date": "DATE",
            "datetime": "TIMESTAMP", "bool": "BOOLEAN"}
SQLITE_TYPES = {"text": "TEXT", "int": "INTEGER", "float": "REAL", "date": "TEXT",
                "datetime": "TEXT", "bool": "INTEGER"}


@dataclass
class DestConfig:
    kind: str = "postgresql"           # postgresql | sqlite
    host: str = ""
    port: int = 5432
    database: str = ""
    user: str = ""
    password: str = field(default="", repr=False)
    schema_name: str = "dataplatform"
    path: str = ""                     # sqlite file

    def public(self) -> dict:
        """Safe to save and to show: no password."""
        d = {k: v for k, v in self.__dict__.items() if k != "password"}
        return d if self.kind == "postgresql" else {"kind": self.kind, "path": self.path}

    def label(self) -> str:
        if self.kind == "sqlite":
            return f"SQLite {self.path}"
        return f"PostgreSQL {self.user}@{self.host}:{self.port}/{self.database} (schema {self.schema_name})"


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _connect(cfg: DestConfig):
    if cfg.kind == "sqlite":
        if not cfg.path:
            raise ValueError("Chưa nhập đường dẫn file SQLite")
        p = Path(cfg.path).expanduser()
        if not p.is_absolute():
            p = APP_DIR / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(p)
    import psycopg
    for name, v in (("server", cfg.host), ("database", cfg.database), ("username", cfg.user)):
        if not v:
            raise ValueError(f"Chưa nhập {name}")
    return psycopg.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user,
                           password=cfg.password, connect_timeout=6, application_name="dataplatform-demo")


def _friendly(exc: Exception) -> str:
    msg = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    low = msg.lower()
    if "password authentication failed" in low:
        return "Sai username hoặc password"
    if "does not exist" in low and "database" in low:
        return msg.replace("FATAL:  ", "") + " (database chưa được tạo)"
    if "connection refused" in low or "actively refused" in low:
        return "Máy từ chối kết nối: sai port hoặc PostgreSQL chưa chạy"
    if "timeout" in low or "timed out" in low:
        return "Hết thời gian chờ: máy không trả lời (sai IP, khác mạng hoặc firewall chặn)"
    if "could not translate host name" in low or "nodename nor servname" in low:
        return "Không tìm thấy server (sai tên hoặc IP)"
    return msg


def verify(cfg: DestConfig) -> dict:
    try:
        conn = _connect(cfg)
    except Exception as e:                                   # noqa: BLE001 - shown to the user
        return {"ok": False, "message": _friendly(e)}
    try:
        cur = conn.cursor()
        if cfg.kind == "sqlite":
            version = "SQLite " + sqlite3.sqlite_version
            cur.execute("CREATE TABLE IF NOT EXISTS _dp_probe (x INTEGER)")
            cur.execute("DROP TABLE _dp_probe")
            fts = _sqlite_has_fts5(conn)
            return {"ok": True, "version": version, "can_create": True, "keyword_index": fts,
                    "vector": False, "message": f"Kết nối được ({version})"}
        cur.execute("SHOW server_version")
        version = "PostgreSQL " + cur.fetchone()[0]
        cur.execute("SELECT has_database_privilege(current_user, current_database(), 'CREATE')")
        can_create = bool(cur.fetchone()[0])
        cur.execute("SELECT count(*) FROM pg_available_extensions WHERE name = 'vector'")
        vector = cur.fetchone()[0] > 0
        msg = f"Kết nối được ({version})"
        if not can_create:
            msg += ", nhưng user không có quyền tạo schema / bảng"
        return {"ok": can_create, "version": version, "can_create": can_create, "keyword_index": True,
                "vector": vector, "message": msg}
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "message": _friendly(e)}
    finally:
        conn.close()


def _sqlite_has_fts5(conn) -> bool:
    try:
        conn.execute("CREATE VIRTUAL TABLE temp._dp_fts USING fts5(x)")
        conn.execute("DROP TABLE temp._dp_fts")
        return True
    except sqlite3.Error:
        return False


# ---------------------------------------------------------------- writing

class _Writer:
    def __init__(self, cfg: DestConfig):
        self.cfg = cfg
        self.pg = cfg.kind == "postgresql"
        self.conn = _connect(cfg)
        self.cur = self.conn.cursor()
        self.types = PG_TYPES if self.pg else SQLITE_TYPES
        if self.pg:
            self.cur.execute(f"CREATE SCHEMA IF NOT EXISTS {q(cfg.schema_name)}")
        else:
            self.cur.execute("PRAGMA foreign_keys = OFF")

    def name(self, table: str) -> str:
        return f"{q(self.cfg.schema_name)}.{q(table)}" if self.pg else q(table)

    def drop(self, table: str) -> None:
        self.cur.execute(f"DROP TABLE IF EXISTS {self.name(table)}" + (" CASCADE" if self.pg else ""))

    def insert(self, table: str, columns: list[str], rows) -> int:
        cols = ", ".join(map(q, columns))
        n = 0
        if self.pg:
            with self.cur.copy(f"COPY {self.name(table)} ({cols}) FROM STDIN") as cp:
                for r in rows:
                    cp.write_row(r)
                    n += 1
            return n
        rows = [tuple(v.isoformat() if isinstance(v, (date, datetime)) else v for v in r) for r in rows]
        self.cur.executemany(f"INSERT INTO {self.name(table)} ({cols}) VALUES ({', '.join('?' * len(columns))})", rows)
        return len(rows)

    def close(self, ok: bool) -> None:
        if ok:
            self.conn.commit()
        else:
            self.conn.rollback()
        self.conn.close()


def _ssot_tables(w: _Writer, schema_dir: Path, log) -> dict:
    graph = json.loads((schema_dir / "graph.json").read_text(encoding="utf-8"))
    enforced = [r for r in graph["relations"] if r.get("enforced")]
    referenced: dict[str, set[str]] = {}
    for r in enforced:
        referenced.setdefault(r["ref_table"], set()).add(r["ref_column"])
    rows_total = 0
    for node in graph["tables"]:
        w.drop(node["name"])
    for node in graph["tables"]:
        t = node["name"]
        cols = [f"  {q(c['name'])} {w.types[c['type']]}" for c in node["columns"]]
        cols.append(f"  PRIMARY KEY ({', '.join(map(q, node['pk']))})")
        cols += [f"  UNIQUE ({q(c)})" for c in sorted(referenced.get(t, ())) if [c] != node["pk"]]
        if not w.pg:                                         # SQLite: no ALTER TABLE ADD FOREIGN KEY
            cols += [f"  FOREIGN KEY ({q(r['column'])}) REFERENCES {q(r['ref_table'])} ({q(r['ref_column'])})"
                     for r in enforced if r["table"] == t]
        w.cur.execute(f"CREATE TABLE {w.name(t)} (\n" + ",\n".join(cols) + "\n)")
        data = pq.read_table(schema_dir / "tables" / f"{t}.parquet")
        n = w.insert(t, data.column_names, zip(*[c.to_pylist() for c in data.columns]) if data.num_rows else [])
        rows_total += n
        log(f"bảng {t}: {n} dòng")
    if w.pg:
        for r in enforced:
            w.cur.execute(f"ALTER TABLE {w.name(r['table'])} ADD FOREIGN KEY ({q(r['column'])}) "
                          f"REFERENCES {w.name(r['ref_table'])} ({q(r['ref_column'])})")
    described = _catalog(w, graph)
    if described:
        log(f"dp_catalog: {described} mô tả bảng / cột")
    return {"tables": len(graph["tables"]), "rows": rows_total, "foreign_keys": len(enforced), "described": described}


def _catalog(w: _Writer, graph: dict) -> int:
    """dp_catalog(table_name, column_name, description): the descriptions of the SSOT tables (glossary of
    the customer's files, or the LLM of step 8b); column_name NULL = the table. PostgreSQL: COMMENT ON too."""
    rows = []
    for node in graph["tables"]:
        if node.get("desc"):
            rows.append((node["name"], None, node["desc"]))
        rows += [(node["name"], c["name"], c["desc"]) for c in node["columns"] if c.get("desc")]
    w.drop("dp_catalog")
    w.cur.execute(f"CREATE TABLE {w.name('dp_catalog')} (table_name TEXT, column_name TEXT, description TEXT)")
    w.insert("dp_catalog", ["table_name", "column_name", "description"], rows)
    if w.pg:
        lit = lambda s: "'" + str(s).replace("'", "''") + "'"
        for t, c, d in rows:
            target = f"TABLE {w.name(t)}" if c is None else f"COLUMN {w.name(t)}.{q(c)}"
            w.cur.execute(f"COMMENT ON {target} IS {lit(d)}")
    return len(rows)


def _schema_docs(w: _Writer, cfg: DestConfig, storage: Path, log) -> dict:
    """dp_schema_docs: one Markdown document per SSOT table; SQLite: schema.md next to the database too."""
    docs = schemadoc.build(storage)
    _text_table(w, "dp_schema_docs", [Chunk(file=f"schema/{t}.md", section=t, page=None, index=0, text=md)
                                      for t, md in docs.items()])
    text = schemadoc.joined(docs, storage.parent.name)
    (storage / "schema" / "schema.md").write_text(text, encoding="utf-8")
    out = {"tables": len(docs), "described": sum(map(schemadoc.described, docs.values()))}
    if not w.pg:
        p = Path(cfg.path).expanduser()
        p = (p if p.is_absolute() else APP_DIR / p).parent / "schema.md"
        p.write_text(text, encoding="utf-8")
        out["file"] = str(p)
    log(f"dp_schema_docs: {out['tables']} tài liệu Markdown ({out['described']} có mô tả)"
        + (f" · {out['file']}" if out.get("file") else ""))
    return out


def _files(w: _Writer, inventory: dict) -> int:
    w.drop("dp_files")
    w.cur.execute(f"CREATE TABLE {w.name('dp_files')} (path TEXT PRIMARY KEY, format TEXT, route TEXT, "
                  f"status TEXT, error TEXT, sha256 TEXT, size BIGINT)")
    rows = [(f["rel_path"], f.get("format"), f.get("route"), f.get("status"),
             f.get("error") or (f"same as {f['duplicate_of']}" if f.get("duplicate_of") else None),
             f.get("sha256"), f.get("size")) for f in inventory.get("files", [])]
    return w.insert("dp_files", ["path", "format", "route", "status", "error", "sha256", "size"], rows)


def _text_table(w: _Writer, table: str, chunks: list[Chunk]) -> str:
    """table(id, file, section, page, chunk_index, text, folded) + a keyword index on folded."""
    from .search import fold                     # accents and case off, same length as the text
    fts = f"{table}_fts"
    w.drop(table)
    if not w.pg:
        w.cur.execute(f"DROP TABLE IF EXISTS {fts}")
    w.cur.execute(f"CREATE TABLE {w.name(table)} (id {'BIGINT' if w.pg else 'INTEGER'} PRIMARY KEY, "
                  f"file TEXT, section TEXT, page INTEGER, chunk_index INTEGER, text TEXT, folded TEXT)")
    w.insert(table, ["id", "file", "section", "page", "chunk_index", "text", "folded"],
             [(i + 1, c.file, c.section, c.page, c.index, c.text, fold(c.text)) for i, c in enumerate(chunks)])
    if w.pg:
        w.cur.execute(f"CREATE INDEX ON {w.name(table)} USING GIN (to_tsvector('simple', folded))")
        return "GIN to_tsvector('simple', folded)"
    if _sqlite_has_fts5(w.conn):
        w.cur.execute(f"CREATE VIRTUAL TABLE {fts} USING fts5(folded, content='{table}', content_rowid='id')")
        w.cur.execute(f"INSERT INTO {fts}({fts}) VALUES ('rebuild')")
        return f"FTS5 {fts}"
    return "none"


def write(cfg: DestConfig, storage: Path, inventory: dict, chunks: list[Chunk], log,
          sheet_text: list[Chunk] = (), drop=()) -> dict:
    """Write everything in one transaction: on any error nothing of this run stays.
    drop: SSOT tables of this run written earlier under another name (renamed by step 8b)."""
    w = _Writer(cfg)
    ok = False
    try:
        for t in drop:
            w.drop(t)
        out = {"destination": cfg.label()}
        if (storage / "schema" / "graph.json").exists():
            out["ssot"] = _ssot_tables(w, storage / "schema", log)
            out["schema_docs"] = _schema_docs(w, cfg, storage, log)
        out["files"] = _files(w, inventory)
        log(f"dp_files: {out['files']} file")
        out["keyword_index"] = _text_table(w, "dp_chunks", list(chunks))
        out["chunks"] = len(chunks)
        log(f"dp_chunks: {out['chunks']} đoạn văn bản, index {out['keyword_index']}")
        _text_table(w, "dp_sheet_text", list(sheet_text))
        out["sheet_chunks"] = len(sheet_text)
        log(f"dp_sheet_text: {out['sheet_chunks']} đoạn từ bảng tính (chỉ để tìm chữ)")
        ok = True
        return out
    finally:
        w.close(ok)
