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


def llm_client(enabled: bool):
    """The local model of step 8b when --llm is given, or None (with a warning when unreachable)."""
    if not enabled:
        return None
    from ..llm import MODEL, URL, connect
    client = connect(cache=DEFAULT_STORAGE_DIR / "llm_cache.json")
    if client is None:
        print(f"warning: --llm: no model '{MODEL}' at {URL}; step 8b uses overrides.json only")
    return client


def refine_report(g: dict) -> str:
    r = g["summary"].get("refine")
    if not r:
        return ""
    lines = [f"  8b ({r['model'] or 'overrides only'}): {r['asked']} asked, {r['cached']} cached, {r['seconds']}s"]
    lines += [f"    kept together {k['table']}.{k['y']} (not by {k['x']}): {k['why']}" for k in r["kept_together"]]
    lines += [f"    renamed {a} -> {b}" for a, b in r["renamed"].items()]
    lines += [f"    error {e}" for e in r["errors"]]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m ssot.schema", description="Steps 7-10: relational schema")
    ap.add_argument("storage", nargs="*", type=Path)
    ap.add_argument("--all", action="store_true", help="every storage/business_*")
    ap.add_argument("--llm", action="store_true", help="step 8b with the local model (ssot/llm.py)")
    args = ap.parse_args()
    targets = sorted(DEFAULT_STORAGE_DIR.glob("business_*")) if args.all else args.storage
    if not targets:
        ap.error("give storage folders or --all")
    llm = llm_client(args.llm)
    for s in targets:
        g = build_schema(s, llm)
        print(report(g) + ("\n" + refine_report(g) if refine_report(g) else ""))


if __name__ == "__main__":
    main()
