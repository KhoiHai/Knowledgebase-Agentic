"""
Group the lines of one reading-flow segment into units (heading / paragraph / list item / table).

Each line break P -> C is decided by these rules, in order, with thresholds measured on the segment itself
(margins, usual line gap):
1. heading <-> body change: split (a multi-line heading continues if P runs to the line end and C has
   the same style)
2. P ends with a hyphen: join
3. vertical gap clearly larger than usual: split
4. C starts lowercase: join
5. C starts with a list marker and P ended a sentence or ended early: split
6. C is indented (first-line indent): split
7. C returns to the margin after an indented P (hanging indent): split
8. P ends early (C's first word would fit on P): split
9. otherwise: join
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field

from ..reading.extract import Line

LIST_RX = re.compile(r"^(\(?\d{1,2}(\.\d{1,2})*[.)](\s|$)|\(?[a-zđ][.)]\s|[-–•●▪◦*+"
                     "\uf0b7\uf0a7"   # private-use bullets of the Symbol / Wingdings fonts
                     r"➢►]\s*"
                     r"|(Điều|Chương|Mục|Phần|Article|Chapter|Section)\s+[\dIVXLC]+\b)")
TERMINAL = (".", "?", "!", ":", ";", "…", ".”", ".\"", "?”", ".)")
DOT_LEADER = re.compile(r"(\.\s?){4,}|…{2,}")
HYPHENS = ("-", "\u00ad", "‐")      # hyphen-minus, soft hyphen, Unicode hyphen


@dataclass
class Unit:
    type: str                      # heading | paragraph | list_item | table
    items: list = field(default_factory=list)
    indent_start: bool = False     # first line is indented
    last_full: bool = False        # last line runs the full width (may continue in the next column/page)


CHAPTER_RX = re.compile(r"^(CHAPTER|CHƯƠNG|PART|PHẦN|SECTION|MỤC|ARTICLE)\s+[\dIVXLC]+[\.:]?$", re.I)


def is_heading_line(l: Line, body_size: float) -> bool:
    t = l.text.strip()
    if not any(c.isalpha() for c in t):
        return False                     # digits / symbols only (bold numbers in a table)
    if l.size >= 1.15 * body_size:
        return True
    letters = [c for c in t if c.isalpha()]
    caps = len(letters) >= 4 and all(c.isupper() for c in letters)
    # short ALL-CAPS lines may end with "." ("CHAPTER 2.")
    caps_dot = caps and t.endswith(".") and len(t.split()) <= 14 and l.size >= 0.8 * body_size
    if (t.endswith((".", ",", ";")) and not caps_dot) or len(t) > 160 or DOT_LEADER.search(t):
        return False                     # also excludes table-of-contents lines with dot leaders
    if l.bold and l.size >= 0.8 * body_size:
        return True
    return caps and len(t.split()) <= 14 and l.size >= 0.8 * body_size   # short ALL-CAPS line


def _text(it) -> str:
    return " ".join(l.text for l in it.lines).strip()


def _first_word_width(it) -> float:
    t = _text(it)
    w = t.split(" ", 1)[0] if t else ""
    return it.bbox.width * (len(w) + 1) / max(len(t), 1)


def _mode_low(values: list[float]) -> float:
    """Left margin = lowest x shared by >= 2 lines (+-2pt), else the minimum."""
    counts: dict[int, list[float]] = {}
    for v in values:
        counts.setdefault(round(v / 2), []).append(v)
    good = [min(vs) for vs in counts.values() if len(vs) >= 2]
    return min(good) if good else min(values)


def group_units(items: list, body_size: float, doc_gap: float | None = None, ref: list | None = None) -> list[Unit]:
    texts = [it for it in items if it.table is None]
    body = [it for it in texts if abs(it.lines[0].size - body_size) <= 0.2 * body_size] or texts
    if len(body) < 6 and ref and texts:
        # too few lines to measure margins: borrow page lines with the same horizontal extent
        x0, x1 = min(it.bbox.x0 for it in texts), max(it.bbox.x1 for it in texts)
        more = [it for it in ref if it.bbox.x0 >= x0 - 2 and it.bbox.x1 <= x1 + 2
                and abs(it.lines[0].size - body_size) <= 0.2 * body_size]
        if len(more) > len(body):
            body = more
    bset = {id(it) for it in body}
    L = _mode_low([it.bbox.x0 for it in body]) if body else 0
    xs1 = sorted(it.bbox.x1 for it in body)
    R = xs1[int(0.9 * (len(xs1) - 1))] if len(xs1) >= 3 else None
    gaps = [b.bbox.y0 - a.bbox.y1 for a, b in zip(texts, texts[1:])
            if id(a) in bset and id(b) in bset and -2 <= b.bbox.y0 - a.bbox.y1 <= 2 * body_size]
    g0 = statistics.median(gaps) if len(gaps) >= 3 else (doc_gap if doc_gap is not None else 0.3 * body_size)
    # usual line pitch: catches paragraph spacing of only 1pt, since pitch inside a paragraph is constant
    pitches = [b.bbox.y1 - a.bbox.y1 for a, b in zip(texts, texts[1:])
               if id(a) in bset and id(b) in bset and abs(a.lines[0].size - b.lines[0].size) < 0.3
               and 0.8 * a.lines[0].size < b.bbox.y1 - a.bbox.y1 < 2.5 * a.lines[0].size]
    p0 = statistics.median(pitches) if len(pitches) >= 4 else None

    def indented(it):
        return it.bbox.x0 > L + 0.7 * it.lines[0].size and (R is None or it.bbox.x0 - L < 0.3 * (R - L))

    def full(it):
        return R is not None and it.bbox.x1 >= R - 1.5 * it.lines[0].size

    units: list[Unit] = []
    for it in items:
        if it.table is not None:
            units.append(Unit("table", [it]))
            continue
        head = all(is_heading_line(l, body_size) for l in it.lines)
        t = _text(it)
        kind = "heading" if head else ("list_item" if LIST_RX.match(t) else "paragraph")
        cur = units[-1] if units else None
        if cur is None or cur.type == "table" or not _join(cur, it, kind, head, body_size, L, R, g0, p0, indented, full):
            units.append(Unit(kind, [it], indent_start=indented(it)))
        else:
            cur.items.append(it)
        units[-1].last_full = full(it)
    return units


def _join(cur: Unit, c, kind: str, c_head: bool, body_size, L, R, g0, p0, indented, full) -> bool:
    """Append line C to the current unit? Rules 1-9 of the module docstring."""
    p = cur.items[-1]
    pl, cl = p.lines[-1], c.lines[0]
    pt, ct = _text(p), _text(c)
    size = max(cl.size, 1)
    gap = c.bbox.y0 - p.bbox.y1
    fits = R is not None and (R - p.bbox.x1) > _first_word_width(c) + 0.3 * size   # P ends early

    # 1. heading <-> body
    if (cur.type == "heading") != c_head:
        if cur.type == "heading" and not fits and gap <= 1.0 * size and not pt.endswith(TERMINAL):
            # multi-line heading whose next line does not qualify as a heading on its own
            letters_p = [ch for ch in pt if ch.isalpha()]
            letters_c = [ch for ch in ct if ch.isalpha()]
            same_style = (cl.bold == pl.bold) and (
                all(ch.isupper() for ch in letters_p) == all(ch.isupper() for ch in letters_c))
            if same_style and (cl.bold or all(ch.isupper() for ch in letters_c)):
                return True
        return False
    if cur.type == "heading":
        # "CHAPTER 1." + title on the next line = one heading
        if CHAPTER_RX.match(pt) and gap <= 1.5 * size and abs(cl.size - pl.size) <= 0.15 * max(cl.size, pl.size):
            return True
        # two headings: split on a clear size change, an early line end or a large gap
        if abs(cl.size - pl.size) > 0.15 * max(cl.size, pl.size) or fits or gap > 1.0 * size:
            return False
        return cl.bold == pl.bold
    # 2. hyphen at the line end
    if pl.text.endswith(HYPHENS):
        return True
    # 3. large vertical gap
    if gap > g0 + max(0.45 * size, 2.5):
        return False
    # 4. lowercase start
    first = ct[:1]
    if first.isalpha() and first.islower():
        return True
    # 4b. line pitch above the usual pitch (small paragraph spacing), same font size only
    pitch = c.bbox.y1 - p.bbox.y1
    if p0 is not None and abs(cl.size - pl.size) < 0.3 and pitch > p0 + max(0.8, 0.07 * size):
        return False
    # 5. list marker
    if kind == "list_item" and (pt.endswith(TERMINAL) or fits or R is None):
        return False
    # 5b. continuation line of a list item, aligned after the marker
    if cur.type == "list_item" and c.bbox.x0 > cur.items[0].bbox.x0 + 2:
        return not fits
    # 6. first-line indent
    if indented(c) and not (abs(c.bbox.x0 - p.bbox.x0) <= 2):
        return False
    # 7. hanging indent: indented P, C back at the margin
    if (len(cur.items) > 1 and indented(p) and abs(c.bbox.x0 - L) <= 2
            and cur.type == "list_item"):
        return False
    # 8. P ends early
    if fits:
        return False
    # clearly different font size
    if abs(cl.size - pl.size) > 0.15 * max(cl.size, pl.size):
        return False
    return True
