"""
For one page: run floats, ordering and paragraph grouping, and build block object

Body blocks get temporary "_" attributes (segment, size, bold, table, title...) that steps in structure/
and tables/merge.py read; pipeline.parse() removes them at the end.
"""
from __future__ import annotations

import statistics

import pymupdf

from ..models import Block
from ..reading.text import clean_text
from ..tables.titles import table_title
from .floats import mark_floats
from .order import Item, group_boxes, merge_rows, order_page
from .paragraphs import group_units


def _block(bid, page, order, btype, role, lines, reason=None, rows=None, level=None, path=None) -> Block:
    bbox = pymupdf.Rect(lines[0].bbox)
    for l in lines[1:]:
        bbox |= l.bbox
    text = "\n".join(" ".join(r) for r in rows) if rows else clean_text("\n".join(l.text for l in lines))
    return Block(id=bid, page=page, order=order, type=btype, role=role, text=text,
                 bbox=tuple(round(v, 1) for v in bbox), reason=reason, rows=rows,
                 heading_level=level, heading_path=list(path or []))


def layout_page(page, pno, lines, tabs, drawings, kind, body_size, heading_sizes, path_stack, order):
    """Blocks of one page: body in reading order, then floats, then noise.
    Returns (blocks, next reading-order index)."""
    images = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
    if kind == "digital":            # OCR font sizes on scanned pages are unreliable
        mark_floats(lines, body_size, images)
    items = [Item(pymupdf.Rect(l.bbox), [l]) for l in lines if l.role == "body" and l.kind == "text"]
    items += [Item(pymupdf.Rect(tb.bbox), [l for l in lines if l.kind == "table"
                                           and tb.bbox.contains(pymupdf.Point(l.xc, l.yc))], tb)
              for tb in tabs]
    items = [it for it in items if it.lines]
    # solid filled rectangles (1-60% of the page, not tables) are kept as one item
    parea = page.rect.width * page.rect.height
    boxes = [pymupdf.Rect(d["rect"]) for d in drawings
             if d.get("fill") is not None and "f" in d.get("type", "f")
             and (d.get("fill_opacity") or 1) >= 0.9 and all(it[0] in ("re", "qu") for it in d.get("items", [("x",)]))
             and sum(d["fill"]) / 3 < 0.97 and 0.01 * parea < pymupdf.Rect(d["rect"]).get_area() < 0.6 * parea
             and not any(tb.bbox.intersects(pymupdf.Rect(d["rect"])) for tb in tabs)]
    items = group_boxes(items, boxes, body_size)
    # images and figure captions cut bands (a figure in mid-page splits the columns)
    cuts = list(images) + [pymupdf.Rect(l.bbox) for l in lines if l.reason == "caption"]
    segments, _ = order_page(items, body_size, cuts, allow_margin=kind == "digital")

    blocks: list[Block] = []
    page_items = [it for _, s in segments for it in s if it.table is None]
    for si, (_, seg) in enumerate(_flows(segments)):
        for u in group_units(merge_rows(seg), body_size, ref=page_items):
            ls = [l for it in u.items for l in it.lines]
            level = None
            if u.type == "heading":
                top = round(max(l.size for l in ls) * 2) / 2
                level = min(1 + sum(1 for s in heading_sizes if s > top), 6)
                text = clean_text(" ".join(l.text for l in ls))
                while path_stack and path_stack[-1][0] >= level:
                    path_stack.pop()
                path_stack.append((level, text))
            rows = u.items[0].table.rows if u.type == "table" else None
            b = _block(f"p{pno}-b{len(blocks)}", pno, order, u.type, "body", ls, rows=rows, level=level,
                       path=[p for _, p in path_stack])
            # temporary layout info for later steps
            b._soft_end = ls[-1].text.endswith("\u00ad")      # ends with a soft hyphen
            b._seg = (pno, si)
            b._indent_start, b._last_full = u.indent_start, u.last_full
            b._size = statistics.median(l.size for l in ls)
            b._bold = all(l.bold for l in ls)
            if u.type == "table":
                b._table = u.items[0].table
                b._title = table_title(u.items[0].table.bbox, lines)
            b._first_on_page = not blocks
            blocks.append(b)
            order += 1

    blocks += _float_blocks(lines, pno, len(blocks))
    for l in lines:
        if l.role == "noise":
            blocks.append(_block(f"p{pno}-b{len(blocks)}", pno, -1, "other", "noise", [l], reason=l.reason))

    # never lose text: lines missed by every step go to the end of the page
    used = {id(l) for _, seg in segments for it in seg for l in it.lines}
    used |= {id(l) for l in lines if l.role in ("float", "noise")}
    lost = [l for l in lines if id(l) not in used]
    if lost:
        blocks.append(_block(f"p{pno}-b{len(blocks)}", pno, order, "paragraph", "body", lost, reason="unplaced"))
        order += 1
    return blocks, order


def _flows(segments) -> list[list]:
    """Rejoin consecutive single-column segments into one flow (XY-cut split them only to find columns).
    A multi-line filled box becomes its own flow, split back into lines."""
    flow: list[list] = []
    for k, (lab, seg) in enumerate(segments):
        nxt = segments[k + 1][0] if k + 1 < len(segments) else None
        single = lab == "wide" or (lab == "col1" and nxt != "col2")
        if single and flow and flow[-1][0]:
            flow[-1][1].extend(seg)
        else:
            flow.append([single, list(seg)])
    out: list[list] = []
    for single, seg in flow:
        cur: list = []
        for it in seg:
            if it.table is None and len(it.lines) > 1:
                if cur:
                    out.append([single, cur])
                    cur = []
                out.append([False, [Item(pymupdf.Rect(l.bbox), [l]) for l in it.lines]])
            else:
                cur.append(it)
        if cur:
            out.append([single, cur])
    return out


def _float_blocks(lines, pno: int, start: int) -> list[Block]:
    """Group float lines that overlap horizontally and are vertically adjacent."""
    groups: list[list] = []
    for l in sorted((l for l in lines if l.role == "float"), key=lambda l: (l.bbox.y0, l.bbox.x0)):
        cap = l.reason == "caption"
        for g in reversed(groups):
            last = g[-1]
            if ((last.reason == "caption") == cap and l.bbox.x0 < max(x.bbox.x1 for x in g)
                    and min(x.bbox.x0 for x in g) < l.bbox.x1 and -2 <= l.bbox.y0 - last.bbox.y1 <= 1.2 * last.size):
                g.append(l)
                break
        else:
            groups.append([l])
    out = []
    for g in sorted(groups, key=lambda g: (g[0].bbox.y0, g[0].bbox.x0)):
        btype = "caption" if g[0].reason == "caption" else "footnote"
        out.append(_block(f"p{pno}-b{start + len(out)}", pno, -1, btype, "float", g, reason=g[0].reason))
    return out
