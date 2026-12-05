"""PDF -> document.json.

    client = DoclingClient(); client.start()     # once at server start
    d = parse_pdf("file.pdf", docling=client)    # dict, schema in output.py
    render_markdown(d) / render_html(d)
"""
from __future__ import annotations

from pathlib import Path

from .output import render_html, render_markdown, to_dict
from .pipeline import parse
from .tables.docling import DoclingClient


def parse_pdf(path: str | Path, docling: DoclingClient | None = None, file_name: str | None = None) -> dict:
    return to_dict(parse(path, docling=docling, file_name=file_name))


__all__ = ["DoclingClient", "parse", "parse_pdf", "render_html", "render_markdown"]
