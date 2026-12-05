"""
Heading levels from font size and numbering style 
"""
from __future__ import annotations

import re

from ..models import Block

_NUM = re.compile(r"^(\d+(?:\.\d+)*)\.?\s")
_ROMAN = re.compile(r"^[IVXLC]+[.)]\s")
_ALPHA = re.compile(r"^[a-zđ][.)]\s")
_WORDNUM = re.compile(r"^(Phần|Chương|Mục|Điều|Part|Chapter|Section|Article)\s+[\dIVXLC]+", re.I)


def flat(text: str) -> str:
    """Join a block's lines into one line."""
    text = re.sub(r"-\n", "-", text)
    return re.sub(r"\s*\n\s*", " ", text).strip()


def _num_key(text: str):
    """Numbering style: ("num", depth) | ("roman",) | ("alpha",) | ("word", "chương") | None."""
    m = _NUM.match(text)
    if m:
        return ("num", m.group(1).count(".") + 1)
    if _ROMAN.match(text):
        return ("roman",)
    if _ALPHA.match(text):
        return ("alpha",)
    m = _WORDNUM.match(text)
    if m:
        return ("word", m.group(1).lower())
    return None


def heading_levels(body: list[Block]) -> dict[str, int]:
    """Level (1-6) of every heading block, by block id.

    Pass 1: rank by font size among real headings (ALL CAPS ranks above mixed case at the same size);
    headings with the same numbering style share a level, and "1.1" is one level below "1.".
    Pass 2: nest by numbering style and compact the levels (_relevel)."""
    def hkey(b):
        letters = [c for c in b.text if c.isalpha()]
        return (-round(getattr(b, "_size", 0) * 2) / 2, 0 if letters and all(c.isupper() for c in letters) else 1)
    hsizes = sorted({hkey(b) for b in body if b.type == "heading"})

    levels: dict = {}
    heads = [b for b in body if b.type == "heading" and b.text]
    first = []
    for b in heads:
        level = min(hsizes.index(hkey(b)) + 1, 6) if hsizes else 2
        key = _num_key(flat(b.text))
        if key in levels:
            level = levels[key]
        elif key and key[0] == "num" and ("num", key[1] - 1) in levels:
            level = min(levels[("num", key[1] - 1)] + 1, 6)
        if key:
            levels.setdefault(key, level)
        first.append((level, key))
    return dict(zip((b.id for b in heads), _relevel(first)))


def _relevel(hs: list[tuple[int, tuple | None]]) -> list[int]:
    """Input: (style level, numbering key) of each heading in reading order.

    1. Documents often print all tiers in one font and separate them only by numbering ("I." -> "2.1." -> "a.").
       Among headings with the same style level and parent, a numbering style seen for the first time right after
       another numbered heading becomes a child tier, and keeps that tier until a higher heading opens a new
       scope. Unnumbered headings are tier 0. The "1." / "1.1" / "1.1.1" family uses the number's depth.
    2. Rank the (level, tier) pairs actually used as 1, 2, 3..."""
    out, scope = [], {}
    for lv, key in hs:
        for l in [l for l in scope if l > lv]:      # a higher heading opens a new scope
            del scope[l]
        sc = scope.setdefault(lv, {"depth": {}, "last": None, "num_base": None})
        if key is None:
            d = 0
        elif key[0] == "num" and sc["num_base"] is not None:
            # depth follows the number of parts, not order of appearance
            d = sc["num_base"] + key[1] - 1
        elif key in sc["depth"]:
            d = sc["depth"][key]
        else:
            d = 0 if sc["last"] is None else min(sc["last"] + 1, 3)
            if key[0] == "num":                       # anchor the number family ("2.1" at tier 1 -> "2." at tier 0)
                sc["num_base"] = max(d - (key[1] - 1), 0)
                d = sc["num_base"] + key[1] - 1
            sc["depth"][key] = d
        if key is not None:
            sc["last"] = d
        out.append((lv, d))
    rank = {k: i + 1 for i, k in enumerate(sorted(set(out)))}
    return [min(rank[k], 6) for k in out]
