"""Read-only views for the page.

browse()       folders of this machine, for the Destination folder picker
file_detail()  how one file of a run was parsed: route and why, tables found (with a preview),
               where its rows went in the SSOT, or for a document its outline and chunks
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import os
import string
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

from .chunks import file_chunks
from .paths import APP_DIR

PREVIEW_ROWS = 8
MAX_DIRS = 400


# ---------------------------------------------------------------- folder picker
def _places() -> list[dict]:
    out = [{"name": "Thư mục của app (runs)", "path": str((APP_DIR / "runs").resolve())},
           {"name": "Thư mục người dùng", "path": str(Path.home())}]
    if os.name == "nt":
        out += [{"name": f"Ổ {d}:", "path": f"{d}:\\"} for d in string.ascii_uppercase if Path(f"{d}:\\").exists()]
    else:
        out.append({"name": "/", "path": "/"})
    return out


def browse(path: str) -> dict:
    p = Path(path).expanduser() if path else APP_DIR / "runs"
    if not p.is_absolute():
        p = APP_DIR / p
    p = p.resolve()
    if not p.is_dir():
        raise ValueError(f"Không thấy thư mục {p}")
    dirs: list[str] = []
    try:
        for e in os.scandir(p):
            if len(dirs) >= MAX_DIRS:
                break
            try:
                if e.is_dir() and not e.name.startswith((".", "$")):
                    dirs.append(e.name)
            except OSError:
                continue
    except PermissionError as e:
        raise ValueError(f"Không có quyền đọc {p}") from e
    return {"path": str(p), "parent": str(p.parent) if p.parent != p else "",
            "dirs": sorted(dirs, key=str.lower), "places": _places()}


def make_dir(parent: str, name: str) -> str:
    name = name.strip()
    if not name or any(c in name for c in '\\/:*?"<>|') or name in (".", ".."):
        raise ValueError("Tên thư mục không hợp lệ")
    p = Path(parent).resolve() / name
    p.mkdir(parents=False, exist_ok=True)
    return str(p)


# ---------------------------------------------------------------- one file of a run
def _plain(v):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if v == v else None
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    return str(v)


def _preview(parquet: Path, drop: set[str]) -> dict:
    t = pq.read_table(parquet)
    cols = [c for c in t.column_names if c not in drop]
    rows = t.select(cols).slice(0, PREVIEW_ROWS).to_pylist()
    return {"columns": cols, "rows": [[_plain(r[c]) for c in cols] for r in rows]}


_lineage_cache: dict[str, tuple[float, dict]] = {}


def _lineage(storage: Path) -> dict[str, Counter]:
    """SSOT table -> rows per source file (from the _source column), cached per schema build."""
    g = storage / "schema" / "graph.json"
    if not g.exists():
        return {}
    key, mtime = str(storage), g.stat().st_mtime
    hit = _lineage_cache.get(key)
    if hit and hit[0] == mtime:
        return hit[1]
    out: dict[str, Counter] = {}
    for p in sorted((storage / "schema" / "tables").glob("*.parquet")):
        if "_source" in pq.read_schema(p).names:
            out[p.stem] = Counter(pq.read_table(p, columns=["_source"]).column(0).to_pylist())
    _lineage_cache[key] = (mtime, out)
    return out


def _ssot_fate(storage: Path, rel: str) -> dict:
    into = [{"table": t, "rows": c[rel]} for t, c in _lineage(storage).items() if c.get(rel)]
    notes = []
    g = storage / "schema" / "graph.json"
    if g.exists():
        for t in json.loads(g.read_text(encoding="utf-8"))["tables"]:
            for n in t.get("notes", []):
                if rel in n and "superseded" in n:
                    newer = n.split("superseded by", 1)[-1].strip(" '")
                    if f"'{rel}'" in n.split("superseded by", 1)[0]:
                        notes.append({"kind": "superseded", "table": t["name"], "by": newer})
    if not into and not notes:
        notes.append({"kind": "deduplicated"})
    return {"into": into, "notes": notes}


def file_detail(storage: Path, rel: str) -> dict:
    inv_path = storage / "inventory.json"
    if not inv_path.exists():
        return {"path": rel, "status": "pending"}
    rec = next((r for r in json.loads(inv_path.read_text(encoding="utf-8"))["files"] if r["rel_path"] == rel), None)
    if rec is None:
        return {"path": rel, "status": "pending"}
    out = {"path": rel, "format": rec.get("format"), "size": rec.get("size"), "status": rec.get("status"),
           "route": rec.get("route"), "reason": (rec.get("route_reason") or {}).get("signals", []),
           "error": rec.get("error"), "duplicate_of": rec.get("duplicate_of"), "stats": rec.get("stats") or {}}
    if rec.get("status") != "parsed":
        return out
    outputs = [storage / o for o in rec.get("outputs", [])]
    if rec.get("route") == "sql":
        manifest = next((p for p in outputs if p.name == "manifest.json"), None)
        tables = []
        if manifest and manifest.exists():
            m = json.loads(manifest.read_text(encoding="utf-8"))
            for t in m.get("tables", []):
                drop = {c["name"] for c in t.get("columns", []) if c.get("role") == "provenance"}
                pv = _preview(manifest.parent / t["file"], drop)
                types = {c["name"]: c.get("type") for c in t.get("columns", [])}
                tables.append({"name": t.get("table"), "caption": t.get("caption"), "rows": t.get("rows"),
                               "sources": t.get("sources", []), "columns": pv["columns"],
                               "types": [types.get(c) for c in pv["columns"]], "preview": pv["rows"]})
        out["tables"] = tables
        out["ssot"] = _ssot_fate(storage, rel)
    else:
        doc_json = next((p for p in outputs if p.name == "document.json"), None)
        if doc_json and doc_json.exists():
            doc = json.loads(doc_json.read_text(encoding="utf-8"))
            out["pages"] = len(doc.get("pages", []))
            out["page_kinds"] = dict(Counter(p.get("kind") for p in doc.get("pages", [])))
            out["outline"] = [{"heading": s.get("heading") or "(không tiêu đề)", "level": s.get("level") or 1,
                               "page": s.get("page"), "elements": len(s.get("elements", [])),
                               "tables": sum(e.get("type") == "table_ref" for e in s.get("elements", []))}
                              for s in doc.get("sections", [])[:300]]
            tbs = []
            for tid, t in list(doc.get("tables", {}).items())[:20]:
                head = t.get("header", [])
                tbs.append({"id": tid, "caption": t.get("caption"), "header": [[_plain(c) for c in r] for r in head[-1:]],
                            "rows": [[_plain(c) for c in r] for r in t.get("rows", [])[:PREVIEW_ROWS]],
                            "total_rows": len(t.get("rows", []))})
            out["doc_tables"] = tbs
            ch = file_chunks(doc, rel)
            out["chunks"] = len(ch)
            out["chunk_preview"] = [{"section": c.section, "page": c.page, "chars": len(c.text),
                                     "text": c.text[:700]} for c in ch[:8]]
    return out
