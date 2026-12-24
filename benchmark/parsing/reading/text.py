"""
Text normalization that keeps line and paragraph breaks.
"""
from __future__ import annotations

import re
import unicodedata

_SPACES = re.compile("[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]")     # unusual spaces
_INVISIBLE = re.compile("[\u00ad\u200b-\u200d\u2060\ufeff]")                 # zero-width, soft hyphen, BOM
_QUOTES = str.maketrans({"\u201c": "\"", "\u201d": "\"", "\u201e": "\"", "\u2018": "\x27", "\u2019": "\x27", "\u201a": "\x27"})
_DASHES = re.compile("[\u2010-\u2015\u2212]")
_LIGATURES = re.compile("[\ufb00-\ufb06]")   # "fi", "ffi"... ligatures break search ("office")


def clean_text(text: str) -> str:
    if not text:
        return ""
    # NFC: Vietnamese letters have two encodings (precomposed vs combining marks)
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # soft hyphen at a line end = word broken by justification: rejoin it
    text = re.sub(r"\u00ad[ \t]*\n[ \t]*", "", text)
    text = _INVISIBLE.sub("", text)
    text = _SPACES.sub(" ", text)
    text = text.translate(_QUOTES)
    text = _DASHES.sub("-", text)
    text = _LIGATURES.sub(lambda m: unicodedata.normalize("NFKC", m.group()), text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)  # at most one blank line between paragraphs
    return text.strip()
