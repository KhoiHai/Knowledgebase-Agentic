"""Decide which pages go to docling (borderless tables) and map docling's tables back onto the page.

find_borderless_regions() finds table-like regions among body lines:
- rows grouped by vertical center; a table row has >= 2 pieces, at least one numeric
- columns = right edges of numeric pieces aligned (+-3pt) over >= 3 rows; a region needs >= 3 numeric rows
  and >= 2 columns
- rejected: a single numeric column (table of contents), a ":" column (label : value lists)
- plus small 2-column tables with a standalone column header (_keyed_regions)
Regions are only hints: docling decides whether a table exists.
to_tables() keeps docling tables that overlap a region and moves their lines out of the text flow.
"""
from __future__ import annotations

import re

import pymupdf

from ...layout.order import Item, detect_columns
from ...reading.extract import Line
from ..ruled import Table

_NUM = re.compile(r"^[\$€£]?\s*[\(\-–—]?\s*[\$€£]?\s*\d[\d.,]*\s*%?\)?$|^(N/A|n/a|–|—|-)$")


def _is_num(tok: str) -> bool:
    return bool(_NUM.match(tok.strip()))


def _numeric_parts(text: str) -> int:
    """Number of numeric tokens in a line ("5,243 $ 11,397 $" -> 2)."""
    toks = [t for t in text.replace("$", " ").split() if t]
    return sum(1 for t in toks if _is_num(t))


def find_borderless_regions(lines: list[Line], body_size: float) -> list[pymupdf.Rect]:
    """Searched per page column: on 2-column pages, lines of both columns at the same height would
    otherwise look like table rows."""
    cand = [l for l in lines if l.role == "body" and l.kind == "text" and l.horizontal and l.text.strip()]
    if len(cand) < 6:
        return []
    x0, x1 = min(l.bbox.x0 for l in cand), max(l.bbox.x1 for l in cand)
    cols = detect_columns([Item(pymupdf.Rect(l.bbox), [l]) for l in cand], body_size, x0, x1)
    out = []
    for a, b in cols:
        inside = [l for l in cand if l.bbox.x0 >= a - 2 and l.bbox.x1 <= b + 2]
        found = _regions_in(inside)
        found += [r for r in _keyed_regions(inside) if not any(r.intersects(f) for f in found)]
        out += found
    return out


def _keyed_regions(cand: list[Line]) -> list[pymupdf.Rect]:
    """Small 2-column tables without numbers ("Depreciation base: (a) / (a) and (b)"):
    - a short column header (<= 5 words) standing alone in the right part of the table
    - below it, >= 2 short values (<= 4 words) within the header's width, at most 3 lines apart
    - each value has a label at the left edge at the same height, not reaching the value column
    """
    out = []
    for h in cand:
        words = h.text.split()
        if not 1 <= len(words) <= 5 or h.text.rstrip().endswith((".", ":", ";", ",")) or _numeric_parts(h.text):
            continue
        lh = h.bbox.height
        if any(l is not h and abs(l.yc - h.yc) < 0.5 * lh and l.bbox.x1 <= h.bbox.x0 for l in cand):
            continue                                   # text on its left: not a column header
        lo, hi = h.bbox.x0 - 10, h.bbox.x1 + 10
        below = sorted((l for l in cand if l is not h and l.bbox.y0 >= h.bbox.y1 - 1
                        and l.bbox.x1 > lo and l.bbox.x0 < hi), key=lambda l: l.bbox.y0)
        vals, labels, y = [], [], h.bbox.y1
        for v in below:
            if (v.bbox.y0 - y > 3 * lh or len(v.text.split()) > 4 or v.bbox.x0 < lo
                    or not lo <= (v.bbox.x0 + v.bbox.x1) / 2 <= hi):
                break
            lab = [l for l in cand if l.bbox.x1 < h.bbox.x0 - 3 and h.bbox.x0 - l.bbox.x0 >= 60
                   and abs(l.yc - v.yc) < 1.2 * lh]
            if not lab:
                break
            vals.append(v)
            labels += lab
            y = v.bbox.y1
        if len(vals) < 2:
            continue
        left = min(l.bbox.x0 for l in labels)       # the header must be in the right part of the table
        if h.bbox.x0 - left < max(0.4 * (h.bbox.x1 - left), 60):
            continue
        rect = pymupdf.Rect(h.bbox)
        for v in vals:
            rect |= v.bbox
        for l in cand:                                 # labels on the left, including wrapped lines
            if (l.bbox.x1 < h.bbox.x0 - 3 and l.bbox.x0 >= left - 3 and l.bbox.y0 >= h.bbox.y0 - 1
                    and l.bbox.y1 <= vals[-1].bbox.y1 + lh):
                rect |= l.bbox
        out.append(rect)
    return out


def _regions_in(cand: list[Line]) -> list[pymupdf.Rect]:
    """Regions made of consecutive numeric rows (labels allowed in between) with >= 2 aligned number columns."""
    if len(cand) < 6:
        return []
    cand.sort(key=lambda l: (l.yc, l.bbox.x0))
    rows: list[list[Line]] = []
    for l in cand:
        if rows and abs(l.yc - sum(x.yc for x in rows[-1]) / len(rows[-1])) <= 0.4 * min(l.height, rows[-1][0].height):
            rows[-1].append(l)
        else:
            rows.append([l])
    for r in rows:
        r.sort(key=lambda l: l.bbox.x0)

    def kind(r):
        if any(l.text.strip() == ":" or l.text.rstrip().endswith(" :") for l in r):
            return "kv"
        nums = sum(_numeric_parts(l.text) for l in r)
        if (len(r) >= 2 or nums >= 2) and nums >= 1:
            return "num"
        if len(r) == 1 and len(r[0].text.split()) <= 8 and not r[0].text.rstrip().endswith((".", ";")):
            return "label"
        return "text"

    kinds = [kind(r) for r in rows]
    regions = []
    i = 0
    while i < len(rows):
        if kinds[i] != "num":
            i += 1
            continue
        j, gap, last_num = i, 0, i
        while j + 1 < len(rows) and gap <= 2:
            k = kinds[j + 1]
            # next row within 3 line heights: a table is one block
            if rows[j + 1][0].bbox.y0 - max(l.bbox.y1 for l in rows[j]) > 3 * rows[j][0].height:
                break
            if k == "num":
                gap, last_num = 0, j + 1
            elif k == "label":
                gap += 1
            else:
                break
            j += 1
        block = rows[i:last_num + 1]
        num_rows = [r for r, k in zip(block, kinds[i:last_num + 1]) if k == "num"]
        # columns = clusters of right edges of numeric pieces seen in >= 3 rows
        edges = sorted(l.bbox.x1 for r in num_rows for l in r if _numeric_parts(l.text))
        clusters, cur = [], []
        for x in edges:
            if cur and x - cur[-1] > 3:
                clusters.append(cur)
                cur = []
            cur.append(x)
        if cur:
            clusters.append(cur)
        strong = [c for c in clusters if len(c) >= 3]
        if len(num_rows) >= 3 and len(strong) >= 2:
            rect = pymupdf.Rect(block[0][0].bbox)
            for r in block:
                for l in r:
                    rect |= l.bbox
            regions.append(rect)
        i = last_num + 1
    return regions


def to_tables(dl_tables: list, regions: list[pymupdf.Rect], lines: list[Line]):
    """Docling tables overlapping a region (>= 50% of the smaller area) -> Table. Lines inside the table whose
    words all appear in it get kind="table"; other lines stay in the text flow."""
    out = []
    for t in dl_tables:
        bb = pymupdf.Rect(t["bbox"])
        if bb.is_empty:
            continue
        hit = any((bb & r).get_area() >= 0.5 * min(bb.get_area(), r.get_area()) for r in regions)
        if not hit:
            continue
        rows = [[c.replace("\n", " ").strip() for c in r] for r in t["grid"]]
        keep = [i for i, r in enumerate(rows) if any(r)]
        if len(keep) < 2:
            continue
        rows = [rows[i] for i in keep]
        spans = [[tuple(s) for s in t["spans"][i]] for i in keep]
        cols = list(t["cols"])
        for j, c in enumerate(cols):               # interpolate missing column coordinates
            if c is None:
                left = next((cols[k][1] for k in range(j - 1, -1, -1) if cols[k]), bb.x0)
                right = next((cols[k][0] for k in range(j + 1, len(cols)) if cols[k]), bb.x1)
                cols[j] = [left, right]
        words = {w for r in rows for c in r for w in re.findall(r"\w+", c.lower())}
        for l in lines:
            if l.role == "body" and l.kind == "text" and bb.contains(pymupdf.Point(l.xc, l.yc)):
                lw = re.findall(r"\w+", l.text.lower())
                # punctuation-only lines ("-" = no data) are cells too; left behind they would split the table
                if not lw or all(w in words for w in lw):
                    l.kind = "table"
        out.append(Table(bb, rows, cols=[tuple(c) for c in cols], first_bold=False, spans=spans,
                         source="docling", header_hint=t["header_rows"]))
    return out
