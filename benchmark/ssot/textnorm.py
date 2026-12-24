"""Text helpers shared by every step: accent folding, slugs, keyword matching."""
from __future__ import annotations

import re
import unicodedata

_SPACES = re.compile(r"\s+")


def fold(text: object) -> str:
    """Lowercase, strip Vietnamese accents, collapse whitespace: 'Tổng  Cộng' -> 'tong cong'."""
    s = unicodedata.normalize("NFD", str(text))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.replace("đ", "d").replace("Đ", "D").lower()
    return _SPACES.sub(" ", s).strip()


def words(text: str) -> str:
    """File / folder name to plain words: 'BaoCao_Thang_10-2025' -> 'bao cao thang 10 2025'."""
    return fold(re.sub(r"[_\-.]+", " ", split_camel(text)))


def split_camel(text: str) -> str:
    """'PhanXíchLong' -> 'Phan Xích Long' (str.isupper: accented lowercase letters stay lowercase)."""
    return "".join(" " + ch if i and ch.isupper() and text[i - 1].islower() else ch for i, ch in enumerate(text))


def slug(text: object, max_len: int = 60) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", fold(text)).strip("_")
    return s[:max_len].rstrip("_") or "table"


def has_term(folded: str, terms: tuple[str, ...]) -> list[str]:
    """Terms (already folded) found as whole words in a folded text."""
    return [t for t in terms if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", folded)]


def clean_str(value: object) -> str:
    return _SPACES.sub(" ", str(value)).strip()
