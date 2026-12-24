"""Initial SSOT parsing, steps 1-6 of the design.

    1 Ingesting   a folder uploaded by the user (archives: not yet)
    2 Listing     walk the tree: path, format, hash, path hints -> FileRecord
    3 Uploading   raw bytes to storage, content-addressed (duplicates stored once)
    4 Inventory   inventory.json, handed to the router
    5 Routing & parsing
                  xlsx / csv            -> SQL-related (by assumption)
                  pdf / docx            -> parsed; SQL-related only if it is one full table
                  txt                   -> SQL-free
    6 Saving      SQL-related -> parquet + manifest.json, SQL-free -> document.json + document.md
"""
from __future__ import annotations

import logging
import traceback
import warnings
from collections.abc import Callable
from pathlib import Path

from parsing import parse_file

from .config import DOCUMENT_FORMATS, TABULAR_FORMATS, TEXT_FORMATS
from .document import text_document, write_document
from .ingest import FileRecord, LocalStorage, scan
from .routing import classify
from .tabular import TabularResult, from_csv, from_document, from_workbook, write_tables

log = logging.getLogger("ssot")


def _save_tables(store: LocalStorage, rec: FileRecord, result: TabularResult) -> None:
    out = store.sql_dir(rec.rel_path)
    source = {"path": rec.rel_path, "sha256": rec.sha256, "format": rec.format, "hints": rec.hints}
    files, manifest = write_tables(result, out, source)
    rec.outputs = [store.relative(p) for p in files]
    rec.stats = {"tables": len(manifest["tables"]), "rows": sum(t["rows"] for t in manifest["tables"])}
    if dropped := manifest.get("dropped_blocks"):
        rec.stats["dropped_blocks"] = len(dropped)


def _save_document(store: LocalStorage, rec: FileRecord, d: dict) -> None:
    files = write_document(d, store.doc_dir(rec.rel_path))
    rec.outputs = [store.relative(p) for p in files]
    rec.stats = {"sections": len(d["sections"]), "tables": len(d["tables"])}


def process(rec: FileRecord, path: Path, store: LocalStorage) -> None:
    """Step 5 + 6 for one file."""
    stem = Path(rec.name).stem
    if rec.format in TABULAR_FORMATS:
        rec.route, rec.route_reason = "sql", {"signals": [f"{rec.format} is tabular by assumption"]}
        result = from_workbook(path, stem) if rec.format == "xlsx" else from_csv(path, stem)
        _save_tables(store, rec, result)
    elif rec.format in DOCUMENT_FORMATS:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            d = parse_file(path, file_name=rec.name)
        decision = classify(d)
        rec.route, rec.route_reason = decision.route, decision.to_dict()
        if decision.route == "sql":
            _save_tables(store, rec, from_document(d, stem))
        else:
            _save_document(store, rec, d)
    elif rec.format in TEXT_FORMATS:
        rec.route, rec.route_reason = "doc", {"signals": ["plain text"]}
        _save_document(store, rec, text_document(path))
    rec.status = "parsed"


def run(source_root: Path, storage_root: Path,
        on_file: Callable[[FileRecord], None] | None = None) -> list[FileRecord]:
    source_root, store = Path(source_root), LocalStorage(storage_root)
    store.reset_outputs()

    records = scan(source_root)                                        # steps 1-2
    for rec in records:                                                # step 3
        if rec.status != "unsupported":
            store.upload(source_root / rec.rel_path, rec)
    store.write_inventory(source_root, records)                        # step 4

    for rec in records:                                                # steps 5-6
        if rec.status == "listed":
            try:
                process(rec, source_root / rec.rel_path, store)
            except Exception as exc:                                   # one bad file must not stop the batch
                rec.status, rec.error = "failed", f"{type(exc).__name__}: {exc}"
                log.debug("%s failed\n%s", rec.rel_path, traceback.format_exc())
        if on_file:
            on_file(rec)
    store.write_inventory(source_root, records)
    return records
