"""Raw zone of the Destination: every source file, byte for byte, stored before anything is parsed.

    store(cfg, files_dir, paths)   copy the downloaded files into the Destination
    parse_input(cfg, work_dir)     the folder the parser reads: the raw zone itself (SQLite) or a copy
                                   read back from the database (PostgreSQL)
    open_raw(cfg, path)            the bytes of one raw file (the Document page opens it)

SQLite (demo): the files go next to the database, in <destination folder>/raw/<path>, untouched; the
table dp_raw lists them (path, size, sha256, where). The folder holds a marker file: a later run
replaces a raw folder it made, never a folder of the user's.
PostgreSQL: the table dp_raw holds the bytes (bytea).
dp_raw is committed on its own, right away: the raw files stay in the Destination even when the
parsing that follows fails.
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path, PurePosixPath

from .destination import DestConfig, _Writer
from .paths import APP_DIR

MARK = ".dataplatform-raw"


class RawError(RuntimeError):
    pass


def sqlite_db(cfg: DestConfig) -> Path:
    p = Path(cfg.path).expanduser()
    return p if p.is_absolute() else APP_DIR / p


def raw_dir(cfg: DestConfig) -> Path:
    return sqlite_db(cfg).parent / "raw"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _safe(rel: str) -> PurePosixPath:
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise RawError(f"đường dẫn không hợp lệ: {rel}")
    return p


def store(cfg: DestConfig, files_dir: Path, paths: list[str], log) -> dict:
    """Copy files_dir/<path> of every path into the Destination's raw zone; returns a summary."""
    rows, total = [], 0
    if cfg.kind == "sqlite":
        d = raw_dir(cfg)
        if d.exists():
            if not (d / MARK).exists() and any(d.iterdir()):
                raise RawError(f"{d} đã có file không phải của app: chọn thư mục lưu khác")
            shutil.rmtree(d)
        d.mkdir(parents=True)
        (d / MARK).write_text("raw files of the last DataPlatform run; replaced by the next run\n", encoding="utf-8")
    w = _Writer(cfg)
    ok = False
    try:
        w.drop("dp_raw")
        w.cur.execute(f"CREATE TABLE {w.name('dp_raw')} (path TEXT PRIMARY KEY, size BIGINT, sha256 TEXT, "
                      f"stored_at TEXT, content {'BYTEA' if w.pg else 'BLOB'})")
        for rel in paths:
            src = files_dir / _safe(rel)
            size, digest = src.stat().st_size, _sha256(src)
            total += size
            if w.pg:
                rows.append((rel, size, digest, "dp_raw.content", src.read_bytes()))
                if len(rows) >= 50:                      # bounded memory: insert as we go
                    w.insert("dp_raw", ["path", "size", "sha256", "stored_at", "content"], rows)
                    rows = []
            else:
                dst = raw_dir(cfg) / _safe(rel)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                rows.append((rel, size, digest, f"raw/{rel}", None))
        if rows:
            w.insert("dp_raw", ["path", "size", "sha256", "stored_at", "content"], rows)
        ok = True
    finally:
        w.close(ok)
    where = str(raw_dir(cfg)) if cfg.kind == "sqlite" else f"bảng {cfg.schema_name}.dp_raw"
    log(f"raw: {len(paths)} file, {total / 1048576:.1f} MB → {where}")
    return {"files": len(paths), "bytes": total, "where": where}


def parse_input(cfg: DestConfig, work_dir: Path) -> Path:
    """Where the parser reads the files: from the Destination's raw zone, checked against dp_raw."""
    w = _Writer(cfg)
    try:
        w.cur.execute(f"SELECT path, sha256{', content' if w.pg else ''} FROM {w.name('dp_raw')}")
        listed = w.cur.fetchall()
    finally:
        w.close(False)
    if cfg.kind == "sqlite":
        d = raw_dir(cfg)
        missing = [p for p, _ in listed if not (d / _safe(p)).is_file()]
        if missing:
            raise RawError(f"raw thiếu {len(missing)} file, vd {missing[0]}")
        return d
    if work_dir.exists():
        shutil.rmtree(work_dir)
    for path, digest, content in listed:
        dst = work_dir / _safe(path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        data = bytes(content)
        if hashlib.sha256(data).hexdigest() != digest:
            raise RawError(f"raw hỏng (sha256 không khớp): {path}")
        dst.write_bytes(data)
    return work_dir


def open_raw(cfg: DestConfig, path: str) -> tuple[bytes, str]:
    """(bytes, file name) of one raw file of the Destination."""
    rel = _safe(path)
    w = _Writer(cfg)
    try:
        w.cur.execute(f"SELECT {'content' if w.pg else 'stored_at'} FROM {w.name('dp_raw')} WHERE path = "
                      + ("%s" if w.pg else "?"), (path,))
        row = w.cur.fetchone()
    finally:
        w.close(False)
    if not row:
        raise RawError("không có file này trong raw của Destination")
    data = bytes(row[0]) if cfg.kind != "sqlite" else (raw_dir(cfg) / rel).read_bytes()
    return data, rel.name


__all__ = ["RawError", "open_raw", "parse_input", "raw_dir", "store"]
