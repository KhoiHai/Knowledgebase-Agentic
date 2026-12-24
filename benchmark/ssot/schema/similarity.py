"""Do two columns (of two tables) hold the same thing? Evidence from the name and the values.

Name: equal after folding, or one is the abbreviation of the other ('SL' ~ 'Số lượng',
'Số HĐ' ~ 'Số hóa đơn', 'ĐVT' ~ 'Đơn vị tính'), else shared words.
Values: text columns that share values (same customers, same products) or, for codes, the same
shape ('AP25110177' ~ 'AP25100004'); numbers of the same magnitude; dates are dates.
Arithmetic role: in a table where quantity x price = amount on every row, the three columns are
'qty', 'price', 'amount' whatever their names ('Giá bán' ~ 'don_gia', even in thousands of đồng).
"""
from __future__ import annotations

import itertools
import math
import re
from collections import Counter
from dataclasses import dataclass, field

import pandas as pd

from ..config import CODE_LIKE_MIN, COLUMN_MATCH_MIN
from ..textnorm import fold
from .model import KINDS_NUMERIC, Table, compatible

_SAMPLE = 5000


def tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", fold(name)) if t]


def _abbreviates(short: list[str], long: list[str]) -> bool:
    """Each word of `short` is a word of `long` or the initials of a run of its words, in order."""
    def go(i: int, j: int) -> bool:
        if i == len(short):
            return j == len(long)
        if j < len(long) and long[j] == short[i] and go(i + 1, j + 1):
            return True
        return any("".join(w[0] for w in long[j:k]) == short[i] and go(i + 1, k)
                   for k in range(j + 2, len(long) + 1))
    return go(0, 0)


def name_sim(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    if ta == tb:
        return 1.0
    if _abbreviates(ta, tb) or _abbreviates(tb, ta):
        return 0.9
    return 0.8 * len(set(ta) & set(tb)) / len(set(ta) | set(tb))


def shape(v: object) -> str:
    """'AP25110177' -> 'AP99999999', 'DL009' -> 'DL999', 'Phạm Quốc Hoa' -> 'a a a'."""
    s = re.sub(r"\d", "9", str(v))
    return re.sub(r"[^\W\dA-Z_]+", "a", s)


@dataclass
class Profile:
    name: str
    kind: str
    values: frozenset
    shapes: Counter
    code_like: bool
    magnitude: float | None
    distinct_ratio: float                        # distinct values / filled rows (1.0 = unique)
    role: str | None = field(default=None)       # qty | price | amount (arithmetic_roles)


def profile(name: str, kind: str, s: pd.Series) -> Profile:
    s = s.dropna()
    ratio = s.nunique() / len(s) if len(s) else 0.0
    if len(s) > _SAMPLE:
        s = s.sample(_SAMPLE, random_state=0)
    if kind == "text":
        vals = s.astype(str)
        shapes = Counter(shape(v) for v in vals)
        total = sum(shapes.values()) or 1
        code_like = bool(len(vals)) and vals.str.contains(r"\d").mean() >= CODE_LIKE_MIN \
            and vals.str.len().max() <= 20
        return Profile(name, kind, frozenset(vals), Counter({k: v / total for k, v in shapes.items()}),
                       code_like, None, ratio)
    mag = None
    if kind in KINDS_NUMERIC and len(s):
        mag = math.log10(abs(float(s.median())) + 1)
    return Profile(name, kind, frozenset(), Counter(), False, mag, ratio)


ARITH_MIN = 0.95                                 # rows where qty x price = amount


def arithmetic_roles(df: pd.DataFrame, kinds: dict[str, str]) -> dict[str, str]:
    """{column: qty | price | amount} for the numeric triple with q x p = a on >= 95% of rows."""
    nums = [c for c in df.columns if kinds.get(c) in KINDS_NUMERIC and df[c].notna().any()]
    best, best_share = {}, ARITH_MIN
    for a in nums:
        for q, p in itertools.combinations([c for c in nums if c != a], 2):
            rows = df[[q, p, a]].dropna().astype(float)
            if len(rows) == 0 or (rows[a] == 0).all():
                continue
            share = ((rows[q] * rows[p] - rows[a]).abs() <= 1).mean()
            if share >= best_share:
                qty, price = sorted((q, p), key=lambda c: rows[c].median())
                best, best_share = {qty: "qty", price: "price", a: "amount"}, share
    return best


def table_profiles(t: Table) -> list[Profile]:
    roles = arithmetic_roles(t.df, t.kinds)
    out = []
    for c in t.df.columns:
        p = profile(c, t.kinds[c], t.df[c])
        p.role = roles.get(c)
        out.append(p)
    return out


def value_sim(a: Profile, b: Profile) -> float:
    if a.kind == "text":
        if not a.values or not b.values:
            return 0.0
        overlap = len(a.values & b.values) / min(len(a.values), len(b.values))
        same_shape = sum(min(a.shapes[k], b.shapes[k]) for k in a.shapes) if a.code_like and b.code_like else 0.0
        return max(overlap, 0.9 * same_shape)
    if a.kind in KINDS_NUMERIC:
        if a.magnitude is None or b.magnitude is None:
            return 0.0
        return max(0.0, 1 - abs(a.magnitude - b.magnitude) / 2)
    return 1.0                                   # date / datetime / bool: the type says it


def column_sim(a: Profile, b: Profile) -> float:
    if not compatible(a.kind, b.kind):
        return 0.0
    n, v = name_sim(a.name, b.name), value_sim(a, b)
    if a.kind == "text":
        return max(n, v)
    if a.kind in ("date", "datetime"):
        return max(COLUMN_MATCH_MIN, 0.5 * n + 0.5)  # a date matches a date; the name decides among several
    same_name = n if n >= 0.9 else 0.0              # same name, other unit (nghìn đồng): still the column
    same_role = 0.9 if a.role and a.role == b.role else 0.0
    return max(0.5 * n + 0.5 * v, same_name, same_role)


def align(a: list[Profile], b: list[Profile]) -> list[tuple[int, int, float]]:
    """Greedy one-to-one matching of the columns of two tables: (index in a, index in b, score)."""
    pairs = sorted(((column_sim(x, y), i, j) for i, x in enumerate(a) for j, y in enumerate(b)), reverse=True)
    used_a, used_b, out = set(), set(), []
    for score, i, j in pairs:
        if score < COLUMN_MATCH_MIN:
            break
        if i not in used_a and j not in used_b:
            used_a.add(i), used_b.add(j)
            out.append((i, j, round(score, 3)))
    return out
