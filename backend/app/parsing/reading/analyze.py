"""
Classify each page (digital / scanned / scanned with OCR layer / empty) and find the body font size.
There is no OCR branch yet: scanned pages are flagged and warned about, never dropped.
"""
from __future__ import annotations

import re

import pymupdf

from .extract import Line

_WORD = re.compile(r"[^\W\d_]+\d*[^\W\d_]*|\d+", re.UNICODE)
_VN_DIACRITIC = re.compile("[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]", re.I)


def image_coverage(page: pymupdf.Page) -> float:
    area = page.rect.width * page.rect.height or 1
    cov = 0.0
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        if not r.is_empty:
            cov += r.width * r.height
    return min(cov / area, 1.0)


def invisible_ratio(page: pymupdf.Page) -> float:
    """
    Share of invisible characters (render mode 3): typical of an OCR layer under a scanned image.
    """
    trace = page.get_texttrace()
    if not trace:
        return 0.0
    n = sum(len(s["chars"]) for s in trace)
    inv = sum(len(s["chars"]) for s in trace if s["type"] == 3 or s.get("opacity", 1) == 0)
    return inv / n if n else 0.0


def _bad_word(w: str) -> bool:
    """
    Word that looks like broken OCR: letters mixed with digits ("Th6ng"), lower->upper inside a word
    ("NgUyen"), or UPPER-UPPER-lower ("BAo"). str.islower/isupper handle accented letters correctly.
    """
    has_digit = any(c.isdigit() for c in w)
    has_alpha = any(c.isalpha() for c in w)
    if has_digit and has_alpha:
        return True
    for a, b in zip(w, w[1:]):
        if a.islower() and b.isupper():
            return True
    for a, b, c in zip(w, w[1:], w[2:]):
        if a.isupper() and b.isupper() and c.islower():
            return True
    return False


def text_quality(text: str) -> float:
    """
    Cleanliness score 0..1 of an existing OCR layer: 1 - share of broken words.

    For Vietnamese text (> 15% of words with diacritics) the score is also capped by that share, since OCR
    without Vietnamese support drops diacritics. Born-digital text scores ~0.95-1.0.
    """
    words = [w for w in _WORD.findall(text) if not w.isdigit() and len(w) > 1]
    if len(words) < 20:
        return 1.0
    clean = 1 - sum(_bad_word(w) for w in words) / len(words)
    vn = sum(1 for w in words if _VN_DIACRITIC.search(w)) / len(words)
    if vn > 0.15:
        return round(min(clean, 0.5 + vn), 3)
    return round(clean, 3)


def classify_page(page: pymupdf.Page, lines: list[Line]) -> tuple[str, float | None]:
    """
    Return (page kind, OCR quality or None).
    """
    chars = sum(len(l.text) for l in lines)
    cov = image_coverage(page)
    if chars < 5:
        return ("scanned" if cov > 0.6 else "empty"), None
    if cov > 0.6:
        if invisible_ratio(page) > 0.8:
            return "scanned_with_ocr", text_quality(" ".join(l.text for l in lines))
    return "digital", None


def body_font_size(lines: list[Line]) -> float:
    """
    Body font size = the size covering the most characters.
    """
    weight: dict[float, int] = {}
    for l in lines:
        if l.horizontal and l.role != "noise":
            k = round(l.size * 2) / 2
            weight[k] = weight.get(k, 0) + len(l.text)
    if not weight:
        return 10.0
    return max(weight, key=weight.get)
