"""
Mark text that is in the file but not visible content.

Reasons: rotated (watermarks), hidden_white (white text on a light background), covered (painted over by
a shape drawn later), signature (digital signature field), off_page. Lines are tagged role="noise", not deleted.
"""
from __future__ import annotations

import bisect
import pymupdf

from .extract import Line


def _lum(rgb) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _int_lum(c: int) -> float:
    return _lum(((c >> 16) & 255, (c >> 8) & 255, c & 255)) / 255


def _filled(drawings):
    """
    Opaque filled shapes: (rect, luminance, draw order)
    """
    out = []
    for d in drawings:
        fill = d.get("fill")
        if fill is None or "f" not in d.get("type", "f"):
            continue
        if (d.get("fill_opacity") or 1) < 0.9:
            continue
        out.append((pymupdf.Rect(d["rect"]), _lum(fill), d.get("seqno", -1)))
    return out


def mark_noise(page: pymupdf.Page, lines: list[Line], drawings: list[dict]) -> None:
    prect = page.rect
    fills = None

    for l in lines:
        if not l.horizontal:
            l.role, l.reason = "noise", "rotated"
        elif not prect.intersects(l.bbox):
            l.role, l.reason = "noise", "off_page"

    # White text is noise only without a dark fill behind it (white on a colored box stays readable).
    whites = [l for l in lines if l.role == "body" and all(_int_lum(c) > 0.95 for c in l.span_colors)]
    if whites:
        fills = fills if fills is not None else _filled(drawings)
        dark = [r for r, lum, _ in fills if lum < 0.85]
        for l in whites:
            c = pymupdf.Point(l.xc, l.yc)
            if not any(r.contains(c) for r in dark):
                l.role, l.reason = "noise", "hidden_white"

    try:
        sig = [w.rect for w in page.widgets() if w.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE]
    except Exception:
        sig = []
    for l in lines:
        if l.role == "body" and any(r.contains(pymupdf.Point(l.xc, l.yc)) for r in sig):
            l.role, l.reason = "noise", "signature"

    # Covered text: only check draw order when a non-white fill overlaps some text.
    # White fills are usually paragraph backgrounds. Plain tuples are used because pymupdf objects are slow here.
    fills = fills if fills is not None else _filled(drawings)
    page_area = prect.width * prect.height
    big = [((r.x0, r.y0, r.x1, r.y1), s) for r, lum, s in fills
           if lum < 0.97 and r.width * r.height < page_area * 0.9]

    def inside(box, x, y):
        return box[0] <= x <= box[2] and box[1] <= y <= box[3]

    suspects = [l for l in lines if l.role == "body" and any(inside(b, l.xc, l.yc) for b, _ in big)]
    if suspects:
        # Text is covered when a fill containing it is drawn after it.
        log = page.get_bboxlog()
        texts = sorted(((r[1] + r[3]) / 2, (r[0] + r[2]) / 2, i) for i, (k, r) in enumerate(log) if "text" in k)
        ys = [t[0] for t in texts]
        fill_keys = {tuple(round(v) for v in b) for b, _ in big}
        paths = [(i, r) for i, (k, r) in enumerate(log)
                 if k == "fill-path" and tuple(round(v) for v in r) in fill_keys]
        for l in suspects:
            lo, hi = bisect.bisect_left(ys, l.bbox.y0), bisect.bisect_right(ys, l.bbox.y1)
            idx = [i for y, x, i in texts[lo:hi] if l.bbox.x0 <= x <= l.bbox.x1]
            if idx and any(i > max(idx) and inside(r, l.xc, l.yc) for i, r in paths):
                l.role, l.reason = "noise", "covered"
