"""Search the Destination: which files contain a text (the Document page).

The text of every file is in dp_chunks (documents, by section) and dp_sheet_text (spreadsheets, by
rows), with a column
`folded`: the same text without accents, lowercase ('Hóa Đơn' -> 'hoa don'), letter for letter, so a
match found in `folded` is at the same place in `text` for the snippet. The query is folded the same
way: 'hoa don', 'HOÁ ĐƠN' and 'hóa đơn' find the same files. File names are searched too.

Candidates come from the keyword index (SQLite FTS5 on `folded`, PostgreSQL GIN); a query the index
cannot take (part of a word: '25-00') falls back to a scan. Every candidate is checked on the text.
"""
from __future__ import annotations

import re
import unicodedata

from .destination import DestConfig, _Writer

SNIPPETS = 3
SNIPPET_CHARS = 90


def fold_char(ch: str) -> str:
    if ch.isspace():
        return " "
    base = "".join(c for c in unicodedata.normalize("NFD", ch) if unicodedata.category(c) != "Mn")
    base = (base or ch).replace("đ", "d").replace("Đ", "D").lower()
    return base[0] if base else ch


def fold(text: str) -> str:
    """Same length as text: position i of the result is character i of text, folded."""
    return "".join(map(fold_char, text))


def _query(q: str) -> tuple[list[str], re.Pattern]:
    words = fold(q).split()
    return words, re.compile(" +".join(map(re.escape, words)))


def _snippet(text: str, start: int, end: int) -> dict:
    a = max(0, start - SNIPPET_CHARS // 2)
    b = min(len(text), end + SNIPPET_CHARS)
    line_start = text.rfind("\n", a, start)
    a = line_start + 1 if line_start >= 0 else a
    line_end = text.find("\n", end, b)
    b = line_end if line_end >= 0 else b
    return {"before": ("…" if a > 0 and text[a - 1] != "\n" else "") + text[a:start].replace("\n", " "),
            "match": text[start:end], "after": text[end:b].replace("\n", " ") + ("…" if b < len(text) and text[b] != "\n" else "")}


TEXT_TABLES = (("dp_chunks", "doc"), ("dp_sheet_text", "sheet"))     # documents, spreadsheet rows


def _candidates(w: _Writer, table: str, kind: str, words: list[str], limit: int) -> list[tuple]:
    cols = f"c.file, c.section, c.page, '{kind}', c.text, c.folded"
    if not w.pg:
        try:
            phrase = '"' + " ".join(words) + '"'
            w.cur.execute(f"SELECT {cols} FROM {table}_fts f JOIN {table} c ON c.id = f.rowid "
                          f"WHERE {table}_fts MATCH ? LIMIT ?", (phrase, limit))
            rows = w.cur.fetchall()
            if rows:
                return rows
        except Exception:                                  # noqa: BLE001 - no FTS5 / no table: scan below
            w.conn.rollback()
    like = " AND ".join(["c.folded LIKE " + ("%s" if w.pg else "?")] * len(words))
    try:
        w.cur.execute(f"SELECT {cols} FROM {w.name(table)} c WHERE {like} LIMIT {int(limit)}",
                      [f"%{x}%" for x in words])
    except Exception:                                      # noqa: BLE001 - written by an older version
        w.conn.rollback()
        return []
    return w.cur.fetchall()


def search(cfg: DestConfig, q: str, limit_files: int = 200) -> dict:
    words, pattern = _query(q)
    if not words or len("".join(words)) < 2:
        return {"query": q, "files": [], "total_files": 0, "total_hits": 0}
    w = _Writer(cfg)
    try:
        rows = [r for table, kind in TEXT_TABLES for r in _candidates(w, table, kind, words, 20000)]
        w.cur.execute(f"SELECT path, format, route, status, size FROM {w.name('dp_files')}")
        info = {r[0]: r[1:] for r in w.cur.fetchall()}
    finally:
        w.close(False)
    files: dict[str, dict] = {}
    for file, section, page, kind, text, folded in rows:
        hits = list(pattern.finditer(folded))
        if not hits:
            continue
        f = files.setdefault(file, {"path": file, "hits": 0, "snippets": [], "in_name": False})
        f["hits"] += len(hits)
        for m in hits[:SNIPPETS - len(f["snippets"])]:
            f["snippets"].append({**_snippet(text, m.start(), m.end()), "section": section, "page": page,
                                  "kind": kind})
    for path in info:                                      # a match in the file's name or folder
        if pattern.search(fold(path)):
            files.setdefault(path, {"path": path, "hits": 0, "snippets": [], "in_name": True})["in_name"] = True
    out = []
    for f in files.values():
        fmt, route, status, size = info.get(f["path"], (None, None, None, None))
        out.append({**f, "format": fmt, "route": route, "status": status, "size": size})
    out.sort(key=lambda f: (-f["in_name"], -f["hits"], f["path"]))
    return {"query": q, "files": out[:limit_files], "total_files": len(out),
            "total_hits": sum(f["hits"] for f in out)}
