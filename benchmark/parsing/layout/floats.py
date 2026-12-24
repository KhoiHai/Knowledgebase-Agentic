"""
Mark floats, the side content kept out of the main reading flow.
"""
from __future__ import annotations
import re

import pymupdf

from ..reading.extract import Line

# (?!\.?\d) makes the whole number match first, so "Table 2.1 are high..." is not read as caption "Table 2."
CAPTION_RX = re.compile(r"^(Hình|Hinh|Fig\.?|Figure|Ảnh|Bảng|Table|Biểu đồ|Sơ đồ)\s*\d+(?:\.\d+)*(?!\.?\d)\s*([\.:]|$)", re.I)
SMALL_RATIO = 0.85


def mark_floats(lines: list[Line], body_size: float, images: list[pymupdf.Rect] | None = None) -> None:
    body = sorted([l for l in lines if l.role == "body" and l.kind == "text"], key=lambda l: (l.bbox.y0, l.bbox.x0))
    for i, cap in enumerate(body):
        if cap.role != "body" or not CAPTION_RX.match(cap.text):
            continue
        cap.role, cap.reason = "float", "caption"
        last = cap
        for l in body[i + 1:]:
            if l.bbox.y0 - last.bbox.y1 > cap.size:
                break
            if (l.role == "body" and abs(l.size - cap.size) < 0.6
                    and l.bbox.x0 < cap.bbox.x1 and l.bbox.x1 > cap.bbox.x0):
                l.role, l.reason = "float", "caption"
                last = l
    # Small text in the middle of the body (e.g. a "Note:" in a standard) stays in place to keep its context.
    normal = [l for l in body if l.role == "body" and abs(l.size - body_size) <= 0.2 * body_size]
    if not normal:
        return
    top, bottom = min(l.bbox.y0 for l in normal), max(l.bbox.y1 for l in normal)

    # Body edge = a position where >= 3 lines align, so one stray line cannot widen the body.
    def edge(values, pick):
        counts: dict[int, int] = {}
        for v in values:
            counts[round(v / 3)] = counts.get(round(v / 3), 0) + 1
        good = [k * 3 for k, c in counts.items() if c >= 3]
        return pick(good) if good else pick(values)
    left = edge([l.bbox.x0 for l in normal], min)
    right = edge([l.bbox.x1 for l in normal], max)
    imgs = images or []
    for l in body:
        if l.role != "body" or l.size > SMALL_RATIO * body_size:
            continue
        near_img = any(abs(l.bbox.y0 - r.y1) < 30 or abs(r.y0 - l.bbox.y1) < 30 or r.intersects(l.bbox)
                       for r in imgs if l.bbox.x0 < r.x1 + 20 and r.x0 - 20 < l.bbox.x1)
        if (l.bbox.y0 >= bottom - 1 or l.bbox.y1 <= top + 1 or l.bbox.x1 <= left + 5
                or l.bbox.x0 >= right - 5 or near_img):
            l.role, l.reason = "float", "small_font"
