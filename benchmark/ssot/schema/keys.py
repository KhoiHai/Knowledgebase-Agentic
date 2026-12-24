"""Step 8a, Primary Key Detection: the smallest set of columns that is unique and complete.

Candidates are complete columns ranked code first (most distinct first), then other text (with
context columns left unresolved by step 7b), date, int; measures (qty / price / amount, floats) and our own _source are never part of a key.
A single key column must be text (an int that happens to be unique is usually a measure).
No natural key within PK_MAX_COLUMNS columns -> a surrogate _id is added when materializing.
"""
from __future__ import annotations

import itertools

from ..config import PK_MAX_COLUMNS
from .group import SOURCE
from .model import Table
from .similarity import arithmetic_roles, profile

_MAX_CANDIDATES = 10


def _candidates(t: Table) -> list[str]:
    roles = arithmetic_roles(t.df, t.kinds)
    cols = [c for c in t.df.columns
            if c != SOURCE and c not in roles and t.kinds[c] != "float" and t.df[c].notna().all()]

    def rank(c: str) -> tuple:
        p = profile(c, t.kinds[c], t.df[c])
        return (not p.code_like, ("text", "date", "datetime", "int").index(t.kinds[c]), -p.distinct_ratio)
    return sorted(cols, key=rank)


def detect_keys(t: Table) -> None:
    """Sets t.pk (empty = no natural key) and t.unique_keys (single text columns that are unique)."""
    t.pk, t.unique_keys = [], []
    if t.rows == 0:
        return
    cands = _candidates(t)
    t.unique_keys = [c for c in cands if t.kinds[c] == "text" and not c.startswith("_") and t.df[c].is_unique]
    if t.unique_keys:
        t.pk = [t.unique_keys[0]]
        return
    for size in range(2, PK_MAX_COLUMNS + 1):
        for combo in itertools.combinations(cands[:_MAX_CANDIDATES], size):
            if t.kinds[combo[0]] == "text" and not t.df.duplicated(subset=list(combo)).any():
                t.pk = list(combo)
                return
