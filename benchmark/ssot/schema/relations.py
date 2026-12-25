"""Step 8a, Relationship Detection: foreign keys by inclusion of values.

A text column C of table A references the key K of table B (its primary key or another unique
column) when the values of C are found in K: value_match = share of the distinct values of C
found in K (>= FK_MIN_MATCH to be proposed), row_match = share of the filled rows of A whose
value is found. row_match is the accuracy of the connection; orphans are listed for the review.
A unique non-code column (a product name) next to another unique one is a 1-1 match, not a FK.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..config import FK_CONFIRMED, FK_MIN_MATCH
from .model import Table
from .similarity import name_sim, profile


@dataclass
class Edge:
    table: str
    column: str
    ref_table: str
    ref_column: str
    value_match: float
    row_match: float
    rows: int                                   # filled rows of the child column
    orphans: list[str] = field(default_factory=list)

    @property
    def confirmed(self) -> bool:
        return self.row_match >= FK_CONFIRMED

    def to_dict(self) -> dict:
        return {**asdict(self), "confirmed": self.confirmed}


def _extends(a: Table, b: Table) -> bool:
    """a adds columns to b's entities: every key of a in b, fewer keys (or as many and fewer columns)."""
    ka, kb = set(a.df[a.pk[0]].dropna()), set(b.df[b.pk[0]].dropna())
    if not ka <= kb:
        return False
    return len(ka) < len(kb) or a.df.shape[1] < b.df.shape[1]


def detect_relations(tables: list[Table]) -> list[Edge]:
    keys = [(b, k) for b in tables for k in dict.fromkeys(
        ([b.pk[0]] if len(b.pk) == 1 and b.kinds[b.pk[0]] == "text" else []) + b.unique_keys)]
    key_values = {(b.name, k): set(b.df[k].dropna()) for b, k in keys}
    edges = []
    for a in tables:
        for c in a.df.columns:
            if c.startswith("_") or a.kinds[c] != "text":
                continue
            # the key of a file table points elsewhere only as an extension (1 - 0..1): a repair log
            # keyed by batch -> the shift log, quotes -> the order register; a split table's key may
            # still point to a catalog
            own_key = a.pk == [c] and a.origin != "split"
            col = a.df[c].dropna()
            distinct = set(col)
            if len(distinct) < 2 or (col.is_unique and not profile(c, "text", col).code_like):
                continue                        # a unique name next to a unique name: 1-1, not a FK
            best = None
            for b, k in keys:
                if b is a:
                    continue
                if own_key and not (b.pk == [k] and b.origin != "split" and _extends(a, b)):
                    continue
                found = distinct & key_values[(b.name, k)]
                if len(found) < 2 or len(found) / len(distinct) < FK_MIN_MATCH:
                    continue
                rows_found = col.isin(found).mean()
                score = (round(rows_found, 6), b.pk == [k], name_sim(c, k), b.df.shape[1])   # then the richer table
                if best is None or score > best[0]:
                    orphans = sorted(map(str, distinct - found))[:5]
                    best = (score, Edge(a.name, c, b.name, k, round(len(found) / len(distinct), 4),
                                        round(float(rows_found), 4), int(len(col)), orphans))
            if best:
                edges.append(best[1])
    return edges
