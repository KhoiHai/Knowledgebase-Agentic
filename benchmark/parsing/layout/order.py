"""
Detect columns and compute the reading order of a page (two-level XY-cut).

Columns: vertical gaps not crossed by any narrow line, with enough lines on both sides.
Order: items spanning the gap ("wide") cut the page into bands; inside a band, the left column is read
before the right one. A heading at the bottom of all columns is treated as wide too.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pymupdf

from ..reading.extract import Line
from ..tables.ruled import Table


@dataclass
class Item:
    """Unit being ordered: one text line or a whole table."""
    bbox: pymupdf.Rect
    lines: list[Line] = field(default_factory=list)
    table: Table | None = None

    @property
    def yc(self):
        return (self.bbox.y0 + self.bbox.y1) / 2


def detect_columns(items: list[Item], body_size: float, page_x0: float, page_x1: float) -> list[tuple[float, float]]:
    """Column x ranges (at most 3)."""
    if len(items) < 4:
        return [(-1e9, 1e9)]
    x0, x1 = page_x0, page_x1
    width = x1 - x0
    # body-size lines only: a big title may straddle the gap and hide it
    narrow = [it for it in items if it.table is None and it.bbox.width < 0.55 * width
              and abs(it.lines[0].size - body_size) <= 0.2 * body_size]
    if len(narrow) < 4:
        return [(-1e9, 1e9)]
    n = int(width) + 2
    cov = [0] * n
    for it in narrow:
        for i in range(max(0, int(it.bbox.x0 - x0)), min(n, int(it.bbox.x1 - x0) + 1)):
            cov[i] += 1
    gaps, i = [], 1
    while i < n - 1:
        if cov[i] == 0:
            j = i
            while j < n and cov[j] == 0:
                j += 1
            if j - i >= 6 and j < n:
                gaps.append((x0 + i, x0 + j))
            i = j
        else:
            i += 1
    need = max(2, 0.12 * len(narrow))
    real = [it for it in narrow if it.bbox.width >= 0.12 * width]   # ignore fragments like item numbers
    cuts = []
    for g0, g1 in gaps:
        left = sum(1 for it in real if it.bbox.x1 <= g0 + 1)
        right = sum(1 for it in real if it.bbox.x0 >= g1 - 1)
        if left >= need and right >= need:
            c = (g0 + g1) / 2
            # columns must be >= 12% of the width (the gap after item numbers is not a column gap)
            if c - (cuts[-1] if cuts else x0) >= 0.12 * width and x1 - c >= 0.12 * width:
                cuts.append(c)
    cuts = cuts[:2]
    bounds = [-1e9] + cuts + [1e9]
    return list(zip(bounds, bounds[1:]))


def _is_heading(l: Line, body_size: float) -> bool:
    return (l.size >= 1.15 * body_size or (l.bold and len(l.text) < 160 and l.size >= 0.9 * body_size
                                            and not l.text.rstrip().endswith((".", ",", ";"))))


def reading_order(items: list[Item], columns, body_size: float) -> list[tuple[str, list[Item]]]:
    """Segments in reading order: ("wide" | "colN", [items])."""
    wide, per_col = [], {i: [] for i in range(len(columns))}
    for it in items:
        ci = next((i for i, (a, b) in enumerate(columns) if it.bbox.x0 >= a - 2 and it.bbox.x1 <= b + 2), None)
        (wide if ci is None else per_col[ci]).append(it)

    if len(columns) > 1:  # a heading below all columns becomes wide
        for ci in per_col:
            for it in list(per_col[ci]):
                if it.table is not None or not _is_heading(it.lines[0], body_size):
                    continue
                nxt = min([w.yc for w in wide if w.yc > it.yc] + [1e9])
                others = [o for cj in per_col if cj != ci for o in per_col[cj]]
                above = any(o.yc < it.yc for o in others)
                below = any(it.yc < o.yc < nxt for cj in per_col for o in per_col[cj] if o is not it)
                if above and not below:
                    per_col[ci].remove(it)
                    wide.append(it)

    cuts = sorted(wide, key=lambda w: w.bbox.y0)
    bounds = [-1e9] + [w.yc for w in cuts] + [1e9]
    out = []
    for bi in range(len(bounds) - 1):
        lo, hi = bounds[bi], bounds[bi + 1]
        if bi > 0:
            out.append(("wide", [cuts[bi - 1]]))
        for ci in range(len(columns)):
            seg = sorted((it for it in per_col[ci] if lo < it.yc < hi), key=lambda it: (it.bbox.y0, it.bbox.x0))
            if seg:
                out.append((f"col{ci + 1}", seg))
    merged = []
    for lab, seg in out:  # merge consecutive wide segments
        if merged and lab == "wide" and merged[-1][0] == "wide":
            merged[-1][1].extend(seg)
        else:
            merged.append((lab, list(seg)))
    return merged


def merge_rows(items: list[Item]) -> list[Item]:
    """Merge lines on the same row (term + description, sub/superscripts) left to right.

    Items on the same row are first re-sorted by x: bold digits sit 1-2pt lower than regular ones, so sorting
    by (y, x) alone could silently swap numbers of adjacent columns."""
    items = list(items)
    k = 0
    while k < len(items):
        j = k
        tol = lambda a, b: max(3.5, 0.4 * min(a.bbox.height, b.bbox.height))
        while (j + 1 < len(items) and items[j + 1].table is None and items[k].table is None
               and abs(items[j + 1].yc - items[k].yc) <= tol(items[k], items[j + 1])):
            j += 1
        if j > k:
            run = sorted(items[k:j + 1], key=lambda it: it.bbox.x0)
            # re-sort only when they do not overlap horizontally
            if all(run[i + 1].bbox.x0 >= run[i].bbox.x1 - 2 for i in range(len(run) - 1)):
                items[k:j + 1] = run
        k = j + 1
    out: list[Item] = []
    for it in items:
        if (out and it.table is None and out[-1].table is None
                and abs(it.yc - out[-1].yc) <= max(3.5, 0.4 * min(it.bbox.height, out[-1].bbox.height))
                and it.bbox.x0 >= out[-1].bbox.x1 - 2):
            out[-1].lines.extend(it.lines)
            out[-1].bbox |= it.bbox
        else:
            out.append(Item(pymupdf.Rect(it.bbox), list(it.lines), it.table))
    return out


def _x_overlap(a: pymupdf.Rect, b: pymupdf.Rect) -> bool:
    return a.x0 < b.x1 and b.x0 < a.x1


def group_boxes(items: list[Item], boxes: list[pymupdf.Rect], body_size: float) -> list[Item]:
    """Each filled box with text becomes one item sized like the box; its text is read in the box's own columns."""
    for box in sorted(boxes, key=lambda r: r.get_area()):
        inside = [it for it in items if it.table is None
                  and box.contains(pymupdf.Point((it.bbox.x0 + it.bbox.x1) / 2, it.yc))]
        if not inside:
            continue
        cols = detect_columns(inside, body_size, box.x0, box.x1)
        lines = [l for _, seg in reading_order(inside, cols, body_size) for it in seg for l in it.lines]
        items = [it for it in items if all(it is not x for x in inside)] + [Item(pymupdf.Rect(box), lines)]
    return items


def order_page(items: list[Item], body_size: float, extra_cuts: list[pymupdf.Rect],
               allow_margin: bool = True) -> tuple[list, int]:
    """1) Cut the page into bands at full-width items (wide lines, tables, boxes, wide images and captions).
    2) Detect and read columns inside each band.
    Returns (segments in reading order, max column count)."""
    if not items:
        return [], 1
    x0 = min(it.bbox.x0 for it in items)
    x1 = max(it.bbox.x1 for it in items)
    width = max(x1 - x0, 1)
    wide = [it for it in items if it.bbox.width >= 0.55 * width]
    wide_ids = {id(it) for it in wide}
    rest = [it for it in items if id(it) not in wide_ids]   # compare by id: Rect equality is slow

    # a narrow line on the same row as a wide line (label | value) is attached to it
    for it in list(rest):
        for w in wide:
            if abs(it.yc - w.yc) <= max(3.5, 0.3 * min(it.bbox.height, w.bbox.height)) and not _x_overlap(it.bbox, w.bbox):
                w.lines = (it.lines + w.lines) if it.bbox.x0 < w.bbox.x0 else (w.lines + it.lines)
                w.bbox |= it.bbox
                rest = [x for x in rest if x is not it]
                break

    cuts = sorted([(w.yc, w) for w in wide] +
                  # images / captions cut bands only when they cross the middle of the text area
                  [((r.y0 + r.y1) / 2, None) for r in extra_cuts if r.width >= 0.55 * width
                   and r.x0 < x0 + 0.4 * width and r.x1 > x0 + 0.6 * width],
                  key=lambda t: t[0])
    bounds = [-1e9] + [y for y, _ in cuts] + [1e9]
    segments, ncols = [], 1
    for bi, (lo, hi) in enumerate(zip(bounds, bounds[1:])):
        if bi > 0 and cuts[bi - 1][1] is not None:
            segments.append(("wide", [cuts[bi - 1][1]]))
        band = [it for it in rest if lo <= it.yc < hi]   # half-open: boundary lines are not lost
        if not band:
            continue
        cols = detect_columns(band, body_size, x0, x1)
        head_wide, tail = [], []
        if len(cols) == 1 and len(band) >= 8:
            # 1-2 lines at the band's top/bottom may straddle the gap: retry without them
            by_y = sorted(band, key=lambda it: it.yc)
            for top, bot in ((1, 0), (2, 0), (0, 1), (0, 2), (1, 1)):
                core = by_y[top:len(by_y) - bot]
                c2 = detect_columns(core, body_size, x0, x1)
                if len(c2) > 1:
                    head_wide, tail = by_y[:top], (by_y[len(by_y) - bot:] if bot else [])
                    band, cols = core, c2
                    break
        segments += [("wide", [it]) for it in head_wide]
        ncols = max(ncols, len(cols))
        # scanned pages: OCR positions are unreliable, so no margin detection
        segments += reading_order(_drop_margin(band, cols, body_size) if allow_margin else band, cols, body_size)
        segments += [("wide", [it]) for it in tail]
    merged = []
    for lab, seg in segments:
        if merged and lab == "wide" and merged[-1][0] == "wide":
            merged[-1][1].extend(seg)
        else:
            merged.append((lab, list(seg)))
    return merged, ncols


def _drop_margin(band: list[Item], cols, body_size: float) -> list[Item]:
    """Lines sticking out >= 15pt left of a column (e.g. an author name in the margin) become floats
    (reason "margin") instead of joining the column."""
    keep = []
    for ci, (a, b) in enumerate(cols):
        col = [it for it in band if it.bbox.x0 >= a - 2 and it.bbox.x1 <= b + 2 and it.table is None]
        starts = sorted(it.bbox.x0 for it in col if abs(it.lines[0].size - body_size) <= 0.2 * body_size)
        if len(starts) >= 4:
            left = starts[len(starts) // 2]
            for it in col:
                # single lines only: a definition list's term column has many aligned lines
                same_x = sum(1 for o in col if abs(o.bbox.x0 - it.bbox.x0) <= 3)
                if it.bbox.x1 < left - 15 and same_x <= 2:
                    for l in it.lines:
                        l.role, l.reason = "float", "margin"
    for it in band:
        if any(l.role == "body" for l in it.lines):
            keep.append(it)
    return keep
