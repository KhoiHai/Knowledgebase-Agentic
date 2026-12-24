"""SQL-free branch: the document's structure (document.json) and contents (document.md).

document.json follows the schema of parsing/output.py (sections, elements, tables, floats); its
Markdown rendering keeps tables whole and carries citation comments for the chunker.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from parsing import render_markdown


def text_document(path: Path) -> dict:
    """A plain-text note in the same schema: one section, one paragraph per non-empty block."""
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    paragraphs = [p.strip() for p in text.replace("\r\n", "\n").split("\n\n") if p.strip()]
    lines = paragraphs[0].split("\n") if paragraphs else []
    heading = lines[0].strip() if len(lines) > 1 or len(paragraphs) > 1 else None
    if heading:
        paragraphs[0] = "\n".join(lines[1:]).strip()
    elements = [{"id": f"e{i}", "type": "paragraph", "text": p, "source": [{"page": 1, "bbox": None}]}
                for i, p in enumerate(x for x in paragraphs if x)]
    return {
        "document": {"file": path.name, "format": "txt", "sha256": hashlib.sha256(raw).hexdigest(),
                     "page_count": 1},
        "pages": [{"number": 1, "kind": "digital"}],
        "sections": [{"id": "s1", "heading": heading, "level": 1, "path": [heading] if heading else [],
                      "page": 1, "elements": elements}],
        "tables": {},
        "floats": [],
    }


def write_document(d: dict, out_dir: Path) -> list[Path]:
    json_path = out_dir / "document.json"
    md_path = out_dir / "document.md"
    json_path.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    md_path.write_text(render_markdown(d), encoding="utf-8")
    return [json_path, md_path]
