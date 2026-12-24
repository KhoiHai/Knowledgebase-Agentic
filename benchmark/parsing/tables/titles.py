"""
Find the numbered title printed right above a table ("Bảng 3: ...", "Table 2.1 ...").

Used to decide whether two table fragments on consecutive pages are the same table.
"""
from __future__ import annotations

import re

_TITLE_RX = re.compile(r"^((Bảng|Table|Biểu|Exhibit)\s*)?\d+(\.\d+)*[\.:]?\s+\S", re.I)
_UNSEEN = ("rotated", "hidden_white", "covered", "off_page", "signature")


def table_title(bbox, lines) -> str | None:
    """
    Title within 3 lines above the table. Long titles wrap, so walk up at most 3 adjacent lines of the
    same size; the lowest line matching the title pattern starts the title.
    Lines tagged as page headers are included: yearbooks repeat the table title on every page.
    """
    seen = [l for l in lines if l.reason not in _UNSEEN and l.bbox.x0 < bbox.x1 and l.bbox.x1 > bbox.x0]
    above = [l for l in seen if l.bbox.y1 <= bbox.y0 + 2 and bbox.y0 - l.bbox.y1 < 3 * max(l.size, 6)]
    if not above:
        return None
    block = [max(above, key=lambda l: l.bbox.y1)]
    while len(block) < 3:
        cur = block[0]
        up = [l for l in seen if l is not cur and l.bbox.y1 <= cur.bbox.y0 + 1
              and cur.bbox.y0 - l.bbox.y1 < 0.8 * max(cur.size, 6) and abs(l.size - cur.size) < 1]
        if not up:
            break
        block.insert(0, max(up, key=lambda l: l.bbox.y1))
    for i in range(len(block) - 1, -1, -1):
        if _TITLE_RX.match(block[i].text.strip()):
            return " ".join(l.text.strip() for l in block[i:])
    return None
