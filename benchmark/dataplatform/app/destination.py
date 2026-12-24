"""Destination: the customer's database, where the results are written.

PostgreSQL is the real case (the customer gives server, port, database, user, password).
SQLite (one file on this machine) is there only so the demo runs without installing a server.

What is written (everything in one PostgreSQL schema, default "dataplatform"):
  <ssot tables>     the relational SSOT of steps 7-10: one table per entity, PRIMARY KEY,
                    FOREIGN KEY for the relations that match on every row
  dp_files          every source file: path, format, route (sql | doc), status, error
  dp_chunks         text chunks of the documents, with a keyword (full-text) index;
                    vectors (embedding) are not computed yet

Tables of a previous run with the same names are replaced; nothing else in the database is touched.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pyarrow.parquet as pq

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
    return {"tables": len(graph["tables"]), "rows": rows_total, "foreign_keys": len(enforced)}


def _files(w: _Writer, inventory: dict) -> int:
    w.drop("dp_files")
    w.cur.execute(f"CREATE TABLE {w.name('dp_files')} (path TEXT PRIMARY KEY, format TEXT, route TEXT, "
                  f"status TEXT, error TEXT, sha256 TEXT, size BIGINT)")
    rows = [(f["rel_path"], f.get("format"), f.get("route"), f.get("status"),
             f.get("error") or (f"same as {f['duplicate_of']}" if f.get("duplicate_of") else None),
             f.get("sha256"), f.get("size")) for f in inventory.get("files", [])]
    return w.insert("dp_files", ["path", "format", "route", "status", "error", "sha256", "size"], rows)


def _chunks(w: _Writer, chunks: list[Chunk]) -> dict:
    w.drop("dp_chunks")
    if not w.pg:
        w.cur.execute("DROP TABLE IF EXISTS dp_chunks_fts")
    w.cur.execute(f"CREATE TABLE {w.name('dp_chunks')} (id {'BIGINT' if w.pg else 'INTEGER'} PRIMARY KEY, "
                  f"file TEXT, section TEXT, page INTEGER, chunk_index INTEGER, text TEXT)")
    n = w.insert("dp_chunks", ["id", "file", "section", "page", "chunk_index", "text"],
                 [(i + 1, c.file, c.section, c.page, c.index, c.text) for i, c in enumerate(chunks)])
    index = "none"
    if w.pg:
        w.cur.execute(f"CREATE INDEX ON {w.name('dp_chunks')} USING GIN (to_tsvector('simple', text))")
        index = "GIN to_tsvector('simple', text)"
    elif _sqlite_has_fts5(w.conn):
        w.cur.execute("CREATE VIRTUAL TABLE dp_chunks_fts USING fts5(text, content='dp_chunks', content_rowid='id')")
        w.cur.execute("INSERT INTO dp_chunks_fts(dp_chunks_fts) VALUES ('rebuild')")
        index = "FTS5 dp_chunks_fts"
    return {"chunks": n, "keyword_index": index}


def write(cfg: DestConfig, storage: Path, inventory: dict, chunks: list[Chunk], log) -> dict:
    """Write everything in one transaction: on any error nothing of this run stays."""
    w = _Writer(cfg)
    ok = False
    try:
        out = {"destination": cfg.label()}
        if (storage / "schema" / "graph.json").exists():
            out["ssot"] = _ssot_tables(w, storage / "schema", log)
        out["files"] = _files(w, inventory)
        log(f"dp_files: {out['files']} file")
        out.update(_chunks(w, chunks))
        log(f"dp_chunks: {out['chunks']} đoạn, index {out['keyword_index']}")
        ok = True
        return out
    finally:
        w.close(ok)
