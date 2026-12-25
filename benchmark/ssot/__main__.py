"""Command line.

    python -m ssot datatest/business_18/data              -> storage/business_18/
    python -m ssot datatest/business_18/data -o out/b18   -> out/b18/
    python -m ssot --all                                  -> every datatest/business_*/data
    ... --no-schema                                       -> steps 1-6 only (no steps 7-10)
"""
from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path

from .config import DATATEST_DIR, DEFAULT_STORAGE_DIR
from .ingest import FileRecord
from .pipeline import run
from .schema import build_schema
from .schema.__main__ import llm_client, refine_report, report


def _default_out(source: Path) -> Path:
    name = source.parent.name if source.name == "data" else source.name
    return DEFAULT_STORAGE_DIR / name


def _line(rec: FileRecord) -> str:
    if rec.status == "parsed":
        if rec.route == "sql":
            what = f"{rec.stats.get('tables', 0)} table(s), {rec.stats.get('rows', 0)} rows"
        else:
            what = f"{rec.stats.get('sections', 0)} section(s), {rec.stats.get('tables', 0)} table(s)"
        return f"  {rec.route:3}  {rec.rel_path}  ->  {what}"
    detail = rec.error or (f"same as {rec.duplicate_of}" if rec.duplicate_of else "")
    return f"  {rec.status.upper()}  {rec.rel_path}  {detail}"


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m ssot", description="Initial SSOT parsing (steps 1-6)")
    ap.add_argument("source", nargs="?", type=Path, help="folder uploaded by the user")
    ap.add_argument("-o", "--out", type=Path, help="storage folder (default: storage/<business>)")
    ap.add_argument("--all", action="store_true", help="run every datatest/business_*/data")
    ap.add_argument("-q", "--quiet", action="store_true", help="only the summary of each batch")
    ap.add_argument("-v", "--verbose", action="store_true", help="tracebacks of failed files")
    ap.add_argument("--no-schema", action="store_true", help="skip steps 7-10 (relational schema)")
    ap.add_argument("--llm", action="store_true", help="step 8b with the local model (ssot/llm.py)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING, format="%(message)s")

    if args.all:
        jobs = [(d, _default_out(d)) for d in sorted(DATATEST_DIR.glob("business_*/data"))]
    elif args.source:
        jobs = [(args.source, args.out or _default_out(args.source.resolve()))]
    else:
        ap.error("give a source folder or --all")

    llm = llm_client(args.llm)
    for source, out in jobs:
        start = time.perf_counter()
        print(f"{source} -> {out}")
        records = run(source, out, on_file=None if args.quiet else lambda r: print(_line(r)))
        counts: dict[str, int] = {}
        for r in records:
            key = r.route if r.status == "parsed" else r.status
            counts[key] = counts.get(key, 0) + 1
        summary = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
        print(f"  = {len(records)} files ({summary}) in {time.perf_counter() - start:.1f}s")
        if not args.no_schema:
            g = build_schema(out, llm)
            text = report(g) + ("\n" + refine_report(g) if refine_report(g) else "")
            print("  " + text.replace("\n", "\n  "))
        print()


if __name__ == "__main__":
    main()
