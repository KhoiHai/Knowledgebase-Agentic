"""
Extract text lines and vector drawings from a page with pymupdf.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import pymupdf

TEXT_FLAGS = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES


@dataclass
class Line:
    page: int
    text: str
    bbox: pymupdf.Rect
    size: float                  # dominant font size (size of most characters)
    fonts: list[str]
    bold: bool                   # every span is bold
    color: int                   # color of the first span
    horizontal: bool
    span_colors: list[int] = field(default_factory=list)
    span_bboxes: list[tuple] = field(default_factory=list)
    role: str = "body"           # body | float | noise
    reason: str | None = None    # why the line is float / noise
    kind: str = "text"           # text | table

    @property
    def yc(self) -> float:
        return (self.bbox.y0 + self.bbox.y1) / 2

    @property
    def xc(self) -> float:
        return (self.bbox.x0 + self.bbox.x1) / 2

    @property
    def width(self) -> float:
        return self.bbox.width

    @property
    def height(self) -> float:
        return max(self.bbox.height, 1.0)


def _main_size(spans) -> float:
    """
    Font size detection
    """
    w: dict[float, int] = {}
    for s in spans:
        k = round(s["size"], 1)
        w[k] = w.get(k, 0) + len(s["text"].strip())
    return max(w, key=lambda k: (w[k], k))


def extract_lines(page: pymupdf.Page, pno: int) -> list[Line]:
    out = []
    for b in page.get_text("dict", flags=TEXT_FLAGS)["blocks"]:
        if b.get("type") != 0:
            continue
        for ln in b["lines"]:
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = "".join(s["text"] for s in ln["spans"]).strip()
            dx, dy = ln["dir"]
            out.append(Line(
                page=pno, text=text, bbox=pymupdf.Rect(ln["bbox"]),
                size=_main_size(spans),
                fonts=[s["font"] for s in spans],
                bold=all((s["flags"] & 16) or "bold" in s["font"].lower() for s in spans),
                color=spans[0]["color"],
                horizontal=abs(dy) < 0.05 and dx > 0,
                span_colors=[s["color"] for s in spans],
                span_bboxes=[tuple(s["bbox"]) for s in spans],
            ))
    return out


def extract_drawings(page: pymupdf.Page) -> list[dict]:
    try:
        return page.get_cdrawings()      # C implementation, much faster
    except Exception:  # older pymupdf versions have no get_cdrawings
        return page.get_drawings()
