"""Parse files of every format: datatest/<fmt>/* -> output/<fmt>/<name>/document.json, .md, .html

    python run.py                    # everything in datatest/pdf, docx, xlsx
    python run.py docx xlsx          # only these formats
    python run.py path/to/file.docx  # chosen files
    python run.py --docling          # PDF: also docling for borderless tables
"""
from __future__ import annotations

import argparse
import json
import sys
sys.dont_write_bytecode = True  # no __pycache__ in the experiment folder
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from parsing import FORMATS, DoclingClient, detect_format, parse_file, render_html, render_markdown  # noqa: E402

EXT = {"pdf": ("*.pdf",), "docx": ("*.docx", "*.docm"), "xlsx": ("*.xlsx", "*.xlsm")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("targets", nargs="*", help="formats (pdf, docx, xlsx) or files")
    ap.add_argument("--docling", action="store_true")
    args = ap.parse_args()

    formats = [t for t in args.targets if t in FORMATS]
    files = [Path(t) for t in args.targets if t not in FORMATS]
    if not files:
        for fmt in formats or FORMATS:
            for pat in EXT[fmt]:
                files += sorted((ROOT / "datatest" / fmt).glob(pat))
    files = [f for f in files if not f.name.startswith("~$")]       # Office lock files
    if not files:
        print("No file in datatest/")
        return

    docling = None
    if args.docling and DoclingClient.available():
        docling = DoclingClient()
        docling.start()
    try:
        for f in files:
            t = time.perf_counter()
            fmt = detect_format(f) or "unknown"
            try:
                d = parse_file(f, docling=docling)
            except Exception:
                print(f"{f.name}: FAILED\n{traceback.format_exc()}")
                continue
            out = ROOT / "output" / fmt / f.stem
            out.mkdir(parents=True, exist_ok=True)
            (out / "document.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            (out / "document.md").write_text(render_markdown(d), encoding="utf-8")
            (out / "document.html").write_text(render_html(d), encoding="utf-8")
            unit = "sheets" if fmt == "xlsx" else "pages"
            print(f"{f.name}: {d['document']['page_count']} {unit}, {len(d['sections'])} sections, "
                  f"{len(d['tables'])} tables, {len(d['floats'])} floats, {time.perf_counter() - t:.2f}s "
                  f"-> {out.relative_to(ROOT)}")
    finally:
        if docling is not None:
            docling.close()


if __name__ == "__main__":
    main()
