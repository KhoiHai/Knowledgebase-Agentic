"""A table of the relational schema being built (steps 7-10)."""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

KINDS_NUMERIC = ("int", "float")


def compatible(a: str, b: str) -> bool:
    groups = ({"int", "float"}, {"date", "datetime"})
    return a == b or any(a in g and b in g for g in groups)


@dataclass
class Table:
    name: str
    df: pd.DataFrame
    kinds: dict[str, str]                         # column -> text | int | float | date | datetime | bool
    sources: list[str] = field(default_factory=list)   # source files (relative paths)
    origin: str = "file"                          # file | union | split | merge
    parent: str | None = None                     # the table it was split from
    notes: list[str] = field(default_factory=list)
    pk: list[str] = field(default_factory=list)
    unique_keys: list[str] = field(default_factory=list)   # single text columns, unique and complete
    checks: list[dict] = field(default_factory=list)       # validations done while building it

    @property
    def rows(self) -> int:
        return len(self.df)

    def project(self, columns: list[str]) -> None:
        self.df = self.df[columns]
        self.kinds = {c: self.kinds[c] for c in columns}
