"""PDF / DOCX / XLSX -> document.json (one schema, see output.py).

    client = DoclingClient(); client.start()          # once at server start (PDF only)
    d = parse_file("file.pdf", docling=client)        # dispatch on the file content
    d = parse_pdf(...) / parse_docx(...) / parse_xlsx(...)
    render_markdown(d) / render_html(d)
"""
from __future__ import annotations

import zipfile
from collections.abc import Callable
from pathlib import Path

from .office import docx as _docx
from .office import xlsx as _xlsx
from .output import render_html, render_markdown, to_dict
from .pipeline import parse
from .tables.docling import DoclingClient

Progress = Callable[[float], None] | None
FORMATS = ("pdf", "docx", "xlsx")


def parse_pdf(path: str | Path, docling: DoclingClient | None = None, file_name: str | None = None,
              progress: Progress = None) -> dict:
    return to_dict(parse(path, docling=docling, file_name=file_name, progress=progress))


def parse_docx(path: str | Path, file_name: str | None = None, progress: Progress = None) -> dict:
    return to_dict(_docx.parse(path, file_name=file_name, progress=progress))


def parse_xlsx(path: str | Path, file_name: str | None = None, progress: Progress = None) -> dict:
    return to_dict(_xlsx.parse(path, file_name=file_name, progress=progress))


def detect_format(path: str | Path) -> str | None:
    """pdf | docx | xlsx from the content (not the extension), None if unsupported.
    .docm / .xlsm (macro) files have the same parts and are accepted; legacy .doc / .xls are not."""
    path = Path(path)
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"PK") and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
        if "word/document.xml" in names:
            return "docx"
        if "xl/workbook.xml" in names:
            return "xlsx"
    return None


def parse_file(path: str | Path, docling: DoclingClient | None = None, file_name: str | None = None,
               progress: Progress = None) -> dict:
    fmt = detect_format(path)
    if fmt == "pdf":
        return parse_pdf(path, docling, file_name, progress)
    if fmt == "docx":
        return parse_docx(path, file_name, progress)
    if fmt == "xlsx":
        return parse_xlsx(path, file_name, progress)
    raise ValueError(f"Unsupported file format: {Path(path).name}")


__all__ = ["DoclingClient", "FORMATS", "detect_format", "parse", "parse_docx", "parse_file", "parse_pdf",
           "parse_xlsx", "render_html", "render_markdown"]
