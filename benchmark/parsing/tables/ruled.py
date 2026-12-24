"""
Detect ruled tables from vector drawings and read them row by row.

page.find_tables() is not used: it costs 2-3.5 s per page. Borderless tables are handled by docling/.

1. Collect horizontal / vertical segments from the drawings.
2. Group touching segments; >= 3 horizontal and >= 2 vertical lines make a table (a single frame does not).
3. Rows lie between consecutive horizontal lines, columns between vertical lines; lines inside a cell are joined.
"""
from __future__ import annotations

from dataclasses import dataclass

import pymupdf

from ..reading.extract import Line


@dataclass
class Table:
    bbox: pymupdf.Rect
    rows: list[list[str]]
    cols: list[tuple[float, float]] = None   # x range of each kept column, used to merge tables across pages
    first_bold: bool = False                 # first row fully bold: hints at a header row
    spans: list = None                       # per row: (first col, last col) of each non-empty cell
    source: str = "rules"                    # "rules" | "docling"
    header_hint: int | None = None           # header row count reported by docling


def ruled_tables(drawings, lines, rect, hf_page: dict) -> list:
    """
    Detect the page's ruled tables. Lines tagged header/footer that lie inside a table are table cells:
    give them back to the body and detect again.
    """
    tabs = detect_tables(drawings, lines, rect)
    back = [l for l in lines if l.role == "noise" and l.reason in ("header", "footer")
            and any(tb.bbox.contains(pymupdf.Point(l.xc, l.yc)) for tb in tabs)]
    if not back:
        return tabs
    for l in back:
        l.role, l.reason = "body", None
    for l in lines:
        l.kind = "text" if l.kind == "table" else l.kind
    for where in ("header", "footer"):
        if hf_page.get(where):
            hf_page[where] = " | ".join(l.text for l in lines if l.role == "noise" and l.reason == where) or None
    return detect_tables(drawings, lines, rect)


def _segments(drawings):
    hs, vs = [], []
    # Decorative strokes much thicker than the usual rules (e.g. an accent bar beside a title box) are not
    # table rules; counting them would pull the title into the table.
    widths = sorted(d.get("width") or 0 for d in drawings if "s" in d.get("type", "") and d.get("width"))
    thick = max(2.0, 3 * widths[len(widths) // 2]) if widths else 1e9
    for d in drawings:
        if "s" in d.get("type", "") and (d.get("width") or 0) > thick:
            continue
        stroked = "s" in d.get("type", "s")
        for it in d.get("items", []):
            if it[0] == "l":
                (x1, y1), (x2, y2) = it[1], it[2]
                if abs(y1 - y2) < 1.5 and abs(x2 - x1) > 15:
                    hs.append((min(x1, x2), max(x1, x2), (y1 + y2) / 2))
                elif abs(x1 - x2) < 1.5 and abs(y2 - y1) > 6:
                    vs.append((min(y1, y2), max(y1, y2), (x1 + x2) / 2))
            elif it[0] == "re":
                r = pymupdf.Rect(it[1])
                if r.height < 2.5 and r.width > 15:
                    hs.append((r.x0, r.x1, (r.y0 + r.y1) / 2))
                elif r.width < 2.5 and r.height > 6:
                    vs.append((r.y0, r.y1, (r.x0 + r.x1) / 2))
                elif stroked and r.width > 15 and r.height > 6:   # outlined frame; filled backgrounds are skipped
                    hs += [(r.x0, r.x1, r.y0), (r.x0, r.x1, r.y1)]
                    vs += [(r.y0, r.y1, r.x0), (r.y0, r.y1, r.x1)]
    return hs, vs


def _merge_collinear(segs, tol=1.5, gap=3.0):
    """
    Merge touching segments on the same coordinate (cell-by-cell borders give hundreds of duplicates).
    """
    out = []
    for a, b, c in sorted(segs, key=lambda t: (round(t[2] / tol), t[0])):
        if out and abs(out[-1][2] - c) <= tol and a <= out[-1][1] + gap:
            pa, pb, pc = out[-1]
            out[-1] = (pa, max(pb, b), pc)
        else:
            out.append((a, b, c))
    return out


def _distinct(values, tol=2.5):
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


def _join_cell(parts: list) -> str:
    """
    Join the lines of one cell. "E-" + "Commerce" -> "E-Commerce"; a standalone dash keeps its space.
    """
    out = ""
    for _, _, t in parts:
        t = t.replace(chr(0xA0), " ").strip()
        out = out + t if out.endswith("-") and not out[-2:-1].isspace() else (out + " " + t if out else t)
    return out


def _split_at(l: Line, cuts: list[float]) -> list[tuple[str, float]]:
    """
    Split a line at x coordinates (character position estimated from width, cut at the nearest space).
    Returns [(text, start x)].
    """
    text, x0, w = l.text, l.bbox.x0, max(l.bbox.width, 1)
    if not cuts or len(text) < 2:
        return [(text, x0)]
    out, start, last = [], 0, x0
    for x in sorted(cuts):
        est = int(round((x - x0) / w * len(text)))
        spaces = [i for i, ch in enumerate(text) if ch == " " and start < i < len(text) - 1]
        if not spaces:
            continue
        k = min(spaces, key=lambda i: abs(i - est))
        if k <= start:
            continue
        out.append((text[start:k].strip(), max(x0 + w * start / len(text), last)))
        start, last = k + 1, x + 0.5          # the next piece starts after the rule
    out.append((text[start:].strip(), max(x0 + w * start / len(text), last)))
    return [(t, fx) for t, fx in out if t]


def detect_tables(drawings, lines: list[Line], page_rect: pymupdf.Rect | None = None) -> list[Table]:
    hs, vs = _segments(drawings)
    hs, vs = _merge_collinear(hs), _merge_collinear(vs)
    if len(hs) < 1 or len(vs) < 2:          # a fragment continued from the previous page may have one rule
        return []
    rects = [pymupdf.Rect(x0, y - 1, x1, y + 1) for x0, x1, y in hs] + \
            [pymupdf.Rect(x - 1, y0, x + 1, y1) for y0, y1, x in vs]
    kinds = ["h"] * len(hs) + ["v"] * len(vs)
    # group touching segments (union-find)
    parent = list(range(len(rects)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    grown = [r + (-3, -3, 3, 3) for r in rects]
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            if grown[i].intersects(grown[j]):
                parent[find(i)] = find(j)
    groups: dict[int, list[int]] = {}
    for i in range(len(rects)):
        groups.setdefault(find(i), []).append(i)

    tables = []
    for idx in groups.values():
        bbox = pymupdf.Rect(rects[idx[0]])
        for i in idx[1:]:
            bbox |= rects[i]
        hseg = [hs[i] for i in idx if kinds[i] == "h"]
        vseg = [vs[i - len(hs)] for i in idx if kinds[i] == "v"]
        # A rule counts as a boundary when it spans >= 20% of the table (partial rules exist under merged header
        # cells). Whether cells merge is decided per row / per column further down.
        xs = [x for x in _distinct([c for _, _, c in vseg])
              if sum(b - a for a, b, c in vseg if abs(c - x) <= 2.5) >= 0.2 * bbox.height]
        cols_ = list(zip([bbox.x0] + xs, xs + [bbox.x1]))

        def covers_col(y):        # horizontal rule covering >= 60% of at least one column
            return any(sum(max(0, min(b, x1) - max(a, x0)) for x0, x1, c in hseg if abs(c - y) <= 2.5)
                       >= 0.6 * (b - a) for a, b in cols_ if b - a > 5)
        ys = [y for y in _distinct([c for _, _, c in hseg])
              if sum(b - a for a, b, c in hseg if abs(c - y) <= 2.5) >= 0.2 * bbox.width or covers_col(y)]
        # A 1-row table is accepted only near the top/bottom of the page: a fragment of a table spilling
        # across pages.
        edge = page_rect is not None and (bbox.y0 < page_rect.y0 + 0.25 * page_rect.height
                                          or bbox.y1 > page_rect.y0 + 0.75 * page_rect.height)
        # spilled fragments often lack a top or bottom border: the frame edges act as implicit rules
        ys_eff = _distinct([bbox.y0] + ys + [bbox.y1])
        if len(xs) < 2 or len(ys_eff) < 2:
            continue
        if len(ys) < 3 and not (len(xs) >= 3 and edge and len(ys_eff) >= 2):
            continue
        if bbox.width < 60 or bbox.height < (12 if edge else 20):
            continue
        inside = [l for l in lines if l.role == "body" and bbox.contains(pymupdf.Point(l.xc, l.yc))]
        if not inside:
            continue
        ys = _distinct([bbox.y0] + ys + [bbox.y1])
        xs = _distinct([bbox.x0] + xs + [bbox.x1])
        rows, used, bold_rows, row_spans = [], set(), [], []
        inner = xs[1:-1]

        def hborder(y, j):         # real horizontal rule at y in column j?
            a, b = xs[j], xs[j + 1]
            return any(abs(c - y) <= 2.5 and min(x1, b) - max(x0, a) >= 0.6 * (b - a) for x0, x1, c in hseg)

        bands = list(zip(ys, ys[1:]))
        grid: dict[tuple[int, int], list] = {}           # (row, col) -> [(y, x, text)]
        band_spans: dict[int, list] = {}
        band_bold: dict[int, list] = {}
        for k, (y0, y1) in enumerate(bands):
            band = [l for l in inside if y0 <= l.yc < y1]
            if not band:
                continue
            # no real vertical rule in this row -> the columns on both sides form one merged cell
            h = y1 - y0
            border = [any(abs(c - x) <= 2.5 and min(b, y1) - max(a, y0) >= 0.6 * h for a, b, c in vseg)
                      for x in inner]
            groups, start = [], 0                       # cells as (first col, last col)
            for j, has in enumerate(border, 1):
                if has:
                    groups.append((start, j - 1))
                    start = j
            groups.append((start, len(xs) - 2))
            band_spans[k] = groups
            for l in band:
                used.add(id(l))
                # a line crossing a real vertical rule holds text of two cells: split it
                # (overlap under 10pt is just text overflowing its cell)
                cuts = [x for x, has in zip(inner, border) if has and l.bbox.x0 + 10 < x < l.bbox.x1 - 10]
                for frag, fx0 in _split_at(l, cuts):
                    # cell = column group containing the text start (long text in a merged cell has a shifted center)
                    g = next((g for g in groups if xs[g[0]] - 2 <= fx0 < xs[g[1] + 1]), groups[-1] if fx0 >= xs[-1] else groups[0])
                    # vertically merged cell: no rule above -> text belongs to the cell's top row
                    top = k
                    while top > 0 and not hborder(ys[top], g[0]):
                        top -= 1
                    grid.setdefault((top, g[0]), []).append((l.bbox.y0, fx0, frag))
                    band_bold.setdefault(top, []).append(l.bold)
        for k in range(len(bands)):
            texts = [_join_cell(sorted(grid.get((k, j), []))) for j in range(len(xs) - 1)]
            if any(texts):
                rows.append(texts)
                bold_rows.append(all(band_bold.get(k, [False])))
                row_spans.append([g for g in band_spans.get(k, [(j, j) for j in range(len(xs) - 1)]) if texts[g[0]]])
        if rows:
            ncol = max(len(r) for r in rows)
            keep = [j for j in range(ncol) if any(j < len(r) and r[j] for r in rows)]   # drop empty columns
            if len(keep) < 2:
                continue        # one text column = a boxed paragraph, not a table
            # only lines placed in a cell belong to the table; the rest return to the text flow
            for l in inside:
                if id(l) in used:
                    l.kind = "table"
            spans = list(zip(xs, xs[1:]))
            pos = {j: k for k, j in enumerate(keep)}
            def remap(g):           # merged cell in original columns -> kept columns
                ks = [pos[j] for j in range(g[0], g[1] + 1) if j in pos]
                return (ks[0], ks[-1]) if ks else None
            tables.append(Table(bbox, [[r[j] if j < len(r) else "" for j in keep] for r in rows],
                                cols=[spans[j] for j in keep], first_bold=bold_rows[0],
                                spans=[[m for m in (remap(g) for g in rs) if m] for rs in row_spans]))
    return tables
