"""Data types shared by the parsing steps.

Two views of the same document:
- physical: ParsedDocument -> Page -> Block, each block inside one page
- logical:  ParsedDocument -> Section -> Element, joined across columns and pages; `parts` points back
  to the source blocks (page, bbox) for citations
The final output is the dict built by output.to_dict.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

BlockType = Literal["heading", "paragraph", "list_item", "table", "caption", "footnote", "figure", "other"]
BlockRole = Literal["body", "float", "noise"]
PageKind = Literal["digital", "scanned", "scanned_with_ocr", "empty", "sheet"]
DocFormat = Literal["pdf", "docx", "xlsx"]


@dataclass
class Block:
    id: str                          # "p3-b12"
    page: int                        # 1-based
    order: int                       # reading order in the whole document (body blocks only)
    type: BlockType
    role: BlockRole                  # body = main flow, float = side content, noise = discarded
    text: str
    bbox: tuple[float, float, float, float] | None   # None for docx / xlsx (no geometry)
    heading_level: int | None = None
    heading_path: list[str] = field(default_factory=list)
    reason: str | None = None        # why it is float / noise ("header", "caption"...)
    rows: list[list[str]] | None = None   # tables only
    loc: str | None = None           # docx: "p12" / "t3" (body order); xlsx: "Sheet1!A1:F20"


@dataclass
class Page:
    number: int                      # xlsx: sheet number
    kind: PageKind
    blocks: list[Block] = field(default_factory=list)
    name: str | None = None          # xlsx: sheet name


@dataclass
class Part:
    block_id: str
    page: int
    bbox: tuple[float, float, float, float] | None
    loc: str | None = None


def part_of(b: Block) -> Part:
    return Part(block_id=b.id, page=b.page, bbox=b.bbox, loc=b.loc)


@dataclass
class Element:
    id: str                          # "e12"
    type: BlockType                  # paragraph | list_item | table
    text: str                        # joined across columns / pages
    parts: list[Part] = field(default_factory=list)
    rows: list[list[str]] | None = None
    header_rows: int = 0             # tables: number of leading header rows
    caption: str | None = None       # tables: "Table 4: ..."
    caption_block: str | None = None # id of the caption block used (not repeated in floats)
    labels: list[str] | None = None  # tables: full column names (header tiers joined)
    source: str = "rules"            # tables: "rules" | "docling"

    @property
    def pages(self) -> list[int]:
        return sorted({p.page for p in self.parts})


@dataclass
class Section:
    id: str                          # "s3"
    heading: str | None              # None = content before the first heading
    level: int                       # 0 for that heading-less section
    path: list[str] = field(default_factory=list)    # heading chain, parent to self
    heading_parts: list[Part] = field(default_factory=list)
    elements: list[Element] = field(default_factory=list)


@dataclass
class ParsedDocument:
    file: str
    sha256: str
    pages: list[Page]
    sections: list[Section] = field(default_factory=list)
    format: DocFormat = "pdf"

    def blocks(self, role: BlockRole | None = None) -> list[Block]:
        out = [b for p in self.pages for b in p.blocks if role is None or b.role == role]
        return sorted(out, key=lambda b: b.order) if role == "body" else out
