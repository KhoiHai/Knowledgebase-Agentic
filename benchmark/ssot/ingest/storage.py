"""Local storage (step 3 "Uploading" and step 6 "Saving").

    <root>/raw/<sha[:2]>/<sha256><ext>        original bytes, content-addressed (dedupe for free)
    <root>/inventory.json                     every file of the batch with its status
    <root>/sql/<rel path without ext>/        SQL-related: <table>.parquet + manifest.json
    <root>/docs/<rel path without ext>/       SQL-free: document.json + document.md

Only this class knows the layout, so a cloud backend can replace it later.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path, PurePosixPath

from ..config import PIPELINE_VERSION
from .inventory import FileRecord


class LocalStorage:
    def __init__(self, root: Path):
        self.root = Path(root)

    def reset_outputs(self) -> None:
        """Derived outputs are rebuilt on every run; raw files are kept (content-addressed)."""
        for sub in ("sql", "docs"):
            shutil.rmtree(self.root / sub, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)

    def upload(self, src: Path, rec: FileRecord) -> Path:
        dst = self.root / "raw" / rec.sha256[:2] / (rec.sha256 + Path(rec.name).suffix.lower())
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        return dst

    def sql_dir(self, rel_path: str) -> Path:
        return self._out("sql", rel_path)

    def doc_dir(self, rel_path: str) -> Path:
        return self._out("docs", rel_path)

    def _out(self, kind: str, rel_path: str) -> Path:
        p = PurePosixPath(rel_path)
        d = self.root / kind / p.parent / p.stem
        d.mkdir(parents=True, exist_ok=True)
        return d

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def write_json(self, path: Path, data: object) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return path

    def write_text(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def write_inventory(self, source_root: Path, records: list[FileRecord]) -> Path:
        counts: dict[str, int] = {}
        for r in records:
            key = f"{r.status}:{r.route}" if r.route else r.status
            counts[key] = counts.get(key, 0) + 1
        return self.write_json(self.root / "inventory.json", {
            "pipeline_version": PIPELINE_VERSION,
            "source_root": str(source_root),
            "summary": dict(sorted(counts.items())),
            "files": [r.to_dict() for r in records],
        })
