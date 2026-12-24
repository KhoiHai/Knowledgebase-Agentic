"""Parse PDFs with the copied parser: datatest/pdf/*.pdf -> output/pdf/<name>/document.json, .md, .html

    python run_pdf.py                 # every PDF in datatest/pdf, rules only
    python run_pdf.py file.pdf ...    # chosen files
    python run_pdf.py --docling       # also docling for borderless tables (slower start)
"""
from __future__ import annotations

import argparse
import json
import sys
sys.dont_write_bytecode = True  # no __pycache__ in the experiment folder
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from parsing import DoclingClient, parse_pdf, render_html, render_markdown  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--docling", action="store_true")
    args = ap.parse_args()

    files = args.files or sorted((ROOT / "datatest" / "pdf").glob("*.pdf"))
    if not files:
        print("No PDF in datatest/pdf")
        return

    docling = None
    if args.docling and DoclingClient.available():
        docling = DoclingClient()
        docling.start()
    try:
        for f in files:
            t = time.perf_counter()
            d = parse_pdf(f, docling=docling)
            out = ROOT / "output" / "pdf" / f.stem
            out.mkdir(parents=True, exist_ok=True)
            (out / "document.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
            (out / "document.md").write_text(render_markdown(d), encoding="utf-8")
            (out / "document.html").write_text(render_html(d), encoding="utf-8")
            print(f"{f.name}: {d['document']['page_count']} pages, {len(d['sections'])} sections, "
                  f"{len(d['tables'])} tables, {time.perf_counter() - t:.1f}s -> {out.relative_to(ROOT)}")
    finally:
        if docling is not None:
            docling.close()


if __name__ == "__main__":
    main()
