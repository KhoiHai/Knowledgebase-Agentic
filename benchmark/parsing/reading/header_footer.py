"""
Mark headers, footers and page numbers across the whole document.

A line is a header/footer when it sits in the top/bottom 12% of the page and, with digits replaced by "#",
repeats at the same position (+-15pt) on at least max(2, 30%) of the pages. A standalone page number
("7", "- 7 -", "Page 7 of 18") also counts. Lines in the middle of a page are never touched.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict

from .extract import Line

ZONE = 0.12
PAGE_NO = re.compile(r"^[-–—\s]*((trang|page|tr\.)\s*)?\d{1,4}(\s*(/|of|trên)\s*\d{1,4})?[-–—\s]*$", re.I)


def _key(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", text)).strip().lower()


def mark_header_footer(pages_lines: list[list[Line]], heights: list[float]) -> dict[int, dict[str, str]]:
    """
    Tag lines in place. Returns {page number: {"header": text, "footer": text}}.
    """
    n = len(pages_lines)
    need = max(2, math.ceil(0.3 * n))
    groups: dict[tuple[str, str], list[tuple[int, float, Line]]] = defaultdict(list)
    for pi, (lines, h) in enumerate(zip(pages_lines, heights)):
        for l in lines:
            if l.role != "body":
                continue
            if l.bbox.y1 <= h * ZONE:
                groups[("header", _key(l.text))].append((pi, l.yc, l))
            elif l.bbox.y0 >= h * (1 - ZONE):
                groups[("footer", _key(l.text))].append((pi, h - l.yc, l))

    # A line sharing its row with other text is a table cell, not a page number.
    def alone(pi, l):
        return not any(o is not l and o.role == "body" and abs(o.yc - l.yc) <= 3 for o in pages_lines[pi])

    found: dict[int, dict[str, list[str]]] = defaultdict(lambda: {"header": [], "footer": []})
    for (where, key), items in groups.items():
        pages = {pi for pi, _, _ in items}
        ys = sorted(y for _, y, _ in items)
        med = ys[len(ys) // 2]
        repeated = len(pages) >= need and all(abs(y - med) <= 15 for y in ys)
        # Repeated numeric-only lines are often cells of a long multi-page table: require them to stand alone.
        numeric = not any(c.isalpha() for c in key)
        for pi, _, l in items:
            if (repeated and (not numeric or alone(pi, l))) or (PAGE_NO.match(l.text) and alone(pi, l)):
                l.role, l.reason = "noise", where
                found[pi][where].append(l.text)
    return {pi + 1: {k: " | ".join(v) for k, v in d.items() if v} for pi, d in found.items()}
