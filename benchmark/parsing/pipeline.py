"""
PDF parsing pipeline: rule-based, with docling only for borderless tables.
Per page:
  1. reading/extract        text lines and vector drawings
  2. reading/analyze        page kind (digital, scanned...)
  3. reading/noise          hidden, rotated and covered text
Whole document:
  4. reading/header_footer  repeated headers, footers, page numbers
Per page:
  5. tables/ruled, docling  tables
  6. layout/floats, order   captions and footnotes, columns, reading order
  7. layout/paragraphs      lines grouped into headings, paragraphs, list items
Whole document:
  8. structure/, tables/    sections, heading levels, joins across pages, table headers and captions
"""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import pymupdf

from .layout import blocks, paragraphs
from .models import Page, ParsedDocument
from .reading import analyze, header_footer, noise
from .reading.extract import extract_drawings, extract_lines
from .structure import sections
from .tables.docling import DoclingClient, find_borderless_regions, to_tables
from .tables.headers import finalize_tables
from .tables.ruled import ruled_tables


def parse(path: str | Path, docling: DoclingClient | None = None, file_name: str | None = None,
          progress: Callable[[float], None] | None = None) -> ParsedDocument:
    """progress(fraction 0..1) is called after each page; it may raise to cancel the parse."""
    path = Path(path)
    use_docling = docling is not None and docling.available()
    report = progress or (lambda _: None)
    with pymupdf.open(str(path)) as doc:  # closed even when parsing fails or is cancelled
        return _parse_open(doc, path, docling if use_docling else None, file_name, report)


def _parse_open(doc, path: Path, docling: DoclingClient | None, file_name: str | None,
                report: Callable[[float], None]) -> ParsedDocument:
    use_docling = docling is not None
    total = max(1, doc.page_count)
    report(0.0)

    # Extracting text and line -> Analyze page type -> Deteting noise
    pages_lines, drawings, kinds = [], [], []
    for pno, page in enumerate(doc, 1):
        lines = extract_lines(page, pno)
        dr = extract_drawings(page)
        kind, _ = analyze.classify_page(page, lines)
        noise.mark_noise(page, lines, dr)
        pages_lines.append(lines)
        drawings.append(dr)
        kinds.append(kind)
        report(0.30 * pno / total)

    # Document level reading
    hf = header_footer.mark_header_footer(pages_lines, [p.rect.height for p in doc])
    body_size = analyze.body_font_size([l for ls in pages_lines for l in ls])
    heading_sizes = sorted({round(l.size * 2) / 2 for ls in pages_lines for l in ls
                            if l.role == "body" and paragraphs.is_heading_line(l, body_size)}, reverse=True)

    out_pages: list[Page] = []
    order = 0
    path_stack: list[tuple[int, str]] = []
    for pi, (page, lines) in enumerate(zip(doc, pages_lines)):
        pno = pi + 1
        # Table detection
        tabs = ruled_tables(drawings[pi], lines, page.rect, hf.get(pno, {}))
        if use_docling and kinds[pi] == "digital":
            regions = find_borderless_regions(lines, body_size)
            if regions:
                found = docling.tables(path, pno)
                if found is not None:            # docling error / timeout: keep the plain text lines
                    tabs += to_tables(found, regions, lines)

        # Layout understanding
        page_blocks, order = blocks.layout_page(page, pno, lines, tabs, drawings[pi], kinds[pi], body_size,
                                                heading_sizes, path_stack, order)
        out_pages.append(Page(number=pno, kind=kinds[pi], blocks=page_blocks))
        report(0.30 + 0.65 * pno / total)

    # Structural reconstruction
    body = sorted((b for p in out_pages for b in p.blocks if b.role == "body"), key=lambda b: b.order)
    sections.join_soft_hyphens(body)
    secs = sections.build_sections(body, body_size)
    finalize_tables(secs, [b for p in out_pages for b in p.blocks if b.role == "float"])
    for b in body:                                      # drop temporary "_" attributes
        for k in [k for k in b.__dict__ if k.startswith("_")]:
            b.__dict__.pop(k)

    return ParsedDocument(file=file_name or path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          pages=out_pages, sections=secs)
