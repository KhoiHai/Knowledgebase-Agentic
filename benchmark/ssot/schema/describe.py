"""Optional description files shipped with the data: README.md, MoTa.md, HuongDan_DuLieu.pdf...

Any document of steps 1-6 (storage/<business>/docs/**/document.md) whose file name says it describes
the data is read as a glossary; nothing is guessed from it, only exact mentions are used:

    | Cột / Thư mục | Ý nghĩa |       a table: the first cell is the term, the others its meaning
    - term: meaning                    a bullet or a line 'term: meaning'
    Cột nv_ban / nv_xu_ly là mã NV     a clause naming columns ('cột X', 'cột X / Y')
    Tồn kho = tổng nhập - tổng bán     other lines: business notes, kept as they are

Uses: a column's description when the term (or a 'cột X' clause) names it, folded; a table's when
the term is a folder its files are in (02_KhoHang); a context value's (CN_NguyenTrai) when a term
names it. Without such a file nothing changes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..textnorm import fold, words

DESCRIPTION_NAMES = ("readme", "mo ta", "huong dan", "data dictionary", "tu dien", "giai thich",
                     "metadata", "ghi chu du lieu", "description", "schema")
TERM_MAX_WORDS = 5                     # 'Dữ liệu quý 3/2025 của Mẹ & Bé An Nhiên: ...' is a sentence
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.+)$")
_PAIR = re.compile(r"^\*{0,2}`?([^:`*]{1,60}?)`?\*{0,2}\s*[:：—–]\s+(.+)$")
_COLUMN_CLAUSE = re.compile(r"\bcot\s+(.+?)(?:\s+la\s+|\s*:\s*|$)")
_GENERIC_PARTS = {"nam", "thang", "ngay", "quy", "tuan", "yyyy", "mm", "dd"}


@dataclass
class Entry:
    term: str
    text: str
    source: str


@dataclass
class Glossary:
    sources: list[str] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)          # lines that are not 'term: meaning'

    def __bool__(self) -> bool:
        return bool(self.entries or self.notes)

    def column(self, name: str) -> list[str]:
        """Meanings given to a column: an entry whose term is the column, or a 'cột X' clause."""
        key, out = words(name), []
        for e in self.entries:
            if words(e.term) == key:
                out.append(e.text)
            for clause in re.split(r"[,;.]\s+", e.text):
                if m := _COLUMN_CLAUSE.search(fold(clause)):
                    named = {words(x) for x in re.split(r"\s*(?:/|,|\bva\b|\bhoac\b)\s*", m[1]) if x.strip()}
                    if key in named:
                        start = re.search(r"(?i)\bc[ộo]t\b", clause)       # drop 'Ghi chú: ' before it
                        out.append(clause[start.start() if start else 0:].strip())
        return list(dict.fromkeys(out))

    def path(self, folders: list[str]) -> list[str]:
        """Meanings of entries whose term is a folder path the given folders start with."""
        have = [words(f) for f in folders]
        out = []
        for e in self.entries:
            for term in re.split(r",\s*", e.term):
                parts = [words(re.sub(r"^\d{1,3}[_\-. ]+", "", p)) for p in term.split("/") if p.strip()]
                parts = [p for p in parts if p and p not in _GENERIC_PARTS]
                if parts and have[:len(parts)] == parts:
                    out.append(e.text)
        return list(dict.fromkeys(out))

    def value(self, raw: str) -> list[str]:
        """Meanings of entries whose term names this folder / sheet value as one of its parts."""
        key = words(raw)
        return list(dict.fromkeys(e.text for e in self.entries
                                  if key in {words(p) for p in re.split(r"[/,]", e.term)}))

    def to_dict(self) -> dict:
        return {"sources": self.sources, "entries": [e.__dict__ for e in self.entries], "notes": self.notes}


def is_description(name: str) -> bool:
    w = words(Path(name).stem)
    return any(re.search(rf"(?<![a-z]){re.escape(t)}(?![a-z])", w) for t in DESCRIPTION_NAMES) \
        or w.replace(" ", "") in {t.replace(" ", "") for t in DESCRIPTION_NAMES}


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse(markdown: str, source: str) -> Glossary:
    g = Glossary(sources=[source])
    header = None
    for raw in _COMMENT.sub("", markdown).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            header = None if not line else header
            continue
        if line.startswith("|"):
            cells = _cells(line)
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            if header is None:
                header = cells
                continue
            meaning = [f"{h}: {c}" if h and len(cells) > 2 else c for h, c in zip(header[1:], cells[1:]) if c]
            if cells[0] and meaning:
                g.entries.append(Entry(cells[0], "; ".join(meaning), source))
            continue
        header = None
        text = m[1] if (m := _BULLET.match(line)) else line
        if (m := _PAIR.match(text)) and "=" not in m[1] and len(m[1].split()) <= TERM_MAX_WORDS:
            g.entries.append(Entry(m[1].strip(), m[2].strip(), source))
        else:
            g.notes.append(text)
    return g


def load_glossary(storage: Path) -> Glossary:
    g = Glossary()
    for doc in sorted((Path(storage) / "docs").rglob("document.md")):
        rel = doc.parent.relative_to(Path(storage) / "docs").as_posix()
        first = doc.read_text(encoding="utf-8")
        name = m[1] if (m := re.search(r"<!-- document: (.+?) ·", first)) else rel
        if not is_description(name):
            continue
        part = parse(first, name)
        g.sources += part.sources
        g.entries += part.entries
        g.notes += part.notes
    return g
