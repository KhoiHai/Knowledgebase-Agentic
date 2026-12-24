"""Docling worker process, started by client.py. Run by file path, so it imports only docling.

Reads one JSON request per line on stdin and answers one JSON line on stdout:
    {"pdf": "<path>", "page": 11}
    -> {"ok": true, "tables": [{bbox, cols, grid, spans, header_rows}]}  |  {"ok": false, "error": "..."}
Settings: no OCR, TableFormer FAST, one page per request. Coordinates are top-left origin in points, like pymupdf.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile


def _table(t, doc) -> dict:
    data = t.data
    nr, nc = data.num_rows, data.num_cols
    grid = [[""] * nc for _ in range(nr)]
    spans = [[] for _ in range(nr)]
    hdr = set()
    for c in data.table_cells:
        r0, c0 = c.start_row_offset_idx, c.start_col_offset_idx
        if 0 <= r0 < nr and 0 <= c0 < nc:
            grid[r0][c0] = (c.text or "").strip()
            if grid[r0][c0]:
                spans[r0].append([c0, c.end_col_offset_idx - 1])
        if getattr(c, "column_header", False):
            hdr.update(range(r0, c.end_row_offset_idx))
    nh = 0
    while nh < nr and nh in hdr:
        nh += 1
    pno = t.prov[0].page_no
    h = doc.pages[pno].size.height
    bb = t.prov[0].bbox.to_top_left_origin(page_height=h)
    xs: dict[int, list] = {}
    for c in data.table_cells:
        if c.bbox is not None and c.end_col_offset_idx - c.start_col_offset_idx == 1:
            cb = c.bbox.to_top_left_origin(page_height=h)
            xs.setdefault(c.start_col_offset_idx, []).append((cb.l, cb.r))
    cols = [[min(a for a, _ in xs[j]), max(b for _, b in xs[j])] if j in xs else None for j in range(nc)]
    return {"bbox": [bb.l, bb.t, bb.r, bb.b], "cols": cols, "grid": grid, "spans": spans, "header_rows": nh}


def _converter():
    from docling.datamodel.accelerator_options import AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
    from docling.document_converter import DocumentConverter, PdfFormatOption

    o = PdfPipelineOptions()
    o.do_ocr = False
    o.do_table_structure = True
    o.table_structure_options.mode = TableFormerMode.FAST
    o.accelerator_options = AcceleratorOptions(
        num_threads=int(os.environ.get("DOCLING_THREADS") or os.cpu_count() or 4), device="cpu")
    conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=o)})
    conv.initialize_pipeline(InputFormat.PDF)          # load models now, not on the first page
    return conv


def _one_page_tables(conv, pdf: str, page: int) -> list:
    """Copy the page into a temporary 1-page PDF and convert it."""
    import pypdfium2 as pdfium

    src = pdfium.PdfDocument(pdf)
    one = pdfium.PdfDocument.new()
    one.import_pages(src, [page - 1])
    fd, tmp = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    one.save(tmp)
    one.close()
    src.close()
    try:
        doc = conv.convert(tmp).document
        return [_table(t, doc) for t in doc.tables if t.prov]
    finally:
        os.remove(tmp)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    conv = _converter()
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            msg = {"ok": True, "tables": _one_page_tables(conv, req["pdf"], req["page"])}
        except Exception as e:  # noqa: BLE001 - report every error so the pipeline can fall back
            msg = {"ok": False, "error": repr(e)}
        print(json.dumps(msg, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
