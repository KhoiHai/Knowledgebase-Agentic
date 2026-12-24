"""python -m ssot.schema storage/business_18 [...]   |   python -m ssot.schema --all"""
from __future__ import annotations

import argparse
from pathlib import Path

from ..config import DEFAULT_STORAGE_DIR
from . import build_schema


def report(g: dict) -> str:
    s = g["summary"]
    lines = [f"{g['business']}: {s['rows_in']} rows -> {s['tables']} tables "
             f"({s['superseded']} superseded, {s['deduplicated']} deduplicated), "
             f"{s['natural_keys']}/{s['tables']} natural keys, {s['relations']} relations "
             f"({s['relations_confirmed']} confirmed, row match {s['row_match']}), "
             f"checks {s['checks_passed']}/{s['checks']}"]
    for t in g["tables"]:
        lines.append(f"  {t['name']:24} {t['rows']:6} rows  pk={t['pk']}")
    for e in g["relations"]:
        lines.append(f"    {e['table']}.{e['column']} -> {e['ref_table']}.{e['ref_column']}  {e['row_match']:.1%}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m ssot.schema", description="Steps 7-10: relational schema")
    ap.add_argument("storage", nargs="*", type=Path)
    ap.add_argument("--all", action="store_true", help="every storage/business_*")
    args = ap.parse_args()
    targets = sorted(DEFAULT_STORAGE_DIR.glob("business_*")) if args.all else args.storage
    if not targets:
        ap.error("give storage folders or --all")
    for s in targets:
        print(report(build_schema(s)))


if __name__ == "__main__":
    main()
