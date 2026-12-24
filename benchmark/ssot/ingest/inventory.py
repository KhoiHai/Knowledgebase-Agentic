"""Steps 1-2: walk the uploaded folder tree and record every file (path, format, hash, status).

Compressed archives are not handled yet: the input is a plain folder.
"""
from __future__ import annotations

import hashlib
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..config import EXTENSIONS, IGNORED_PREFIXES
from .hints import path_hints


@dataclass
class FileRecord:
    rel_path: str                      # posix path relative to the input root: the file's id
    name: str
    format: str | None                 # xlsx | csv | pdf | docx | txt | None (unsupported)
    size: int
    sha256: str
    hints: dict
    status: str = "listed"             # listed -> parsed | failed | duplicate | unsupported
    duplicate_of: str | None = None
    route: str | None = None           # sql | doc
    route_reason: dict | None = None
    outputs: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, [], {})}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sniff_format(path: Path) -> str | None:
    """Format from the extension, checked against the content (a renamed file is not trusted)."""
    fmt = EXTENSIONS.get(path.suffix.lower())
    with open(path, "rb") as f:
        head = f.read(4096)
    if fmt == "pdf":
        return fmt if head.startswith(b"%PDF-") else None
    if fmt in ("xlsx", "docx"):
        if not (head.startswith(b"PK") and zipfile.is_zipfile(path)):
            return None
        with zipfile.ZipFile(path) as z:
            part = "xl/workbook.xml" if fmt == "xlsx" else "word/document.xml"
            return fmt if part in z.namelist() else None
    if fmt in ("csv", "txt"):
        return None if b"\x00" in head and not head.startswith((b"\xff\xfe", b"\xfe\xff")) else fmt
    return None


def scan(root: Path) -> list[FileRecord]:
    """Every file under root in a stable order; byte-identical files are marked as duplicates."""
    records: list[FileRecord] = []
    first_by_hash: dict[str, str] = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root)
        if any(part.startswith(IGNORED_PREFIXES) for part in rel.parts):
            continue
        rec = FileRecord(rel_path=rel.as_posix(), name=path.name, format=sniff_format(path),
                         size=path.stat().st_size, sha256=_sha256(path), hints=path_hints(rel.as_posix()))
        if rec.format is None:
            rec.status = "unsupported"
        elif rec.sha256 in first_by_hash:
            rec.status, rec.duplicate_of = "duplicate", first_by_hash[rec.sha256]
        else:
            first_by_hash[rec.sha256] = rec.rel_path
        records.append(rec)
    return records
