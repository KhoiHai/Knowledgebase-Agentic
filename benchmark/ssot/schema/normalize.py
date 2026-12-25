"""Step 8a, Normalization.

Split: information repeated on many rows moves to its own table. A code column X that repeats
(an order id on each line, a customer code on each order) determines Y when every X has a single
Y; such Ys (text / date, not constant, never filled where X is empty) move to a table keyed by X
and only X stays. Applied again to the new table: lines -> orders -> customers; lines -> products.
Lossless: the moved values are rebuilt by joining on X.

Merge: a table split from another whose single text key values are (>= ENTITY_MERGE_MIN) found in
the key of another is the same entity (the customers split from the orders, all in the customer list
of 02_DanhMuc): rows and columns are combined. Two tables of their own files are not merged (a repair
log keyed by batch, a shipment register whose codes are vouchers of the stock ledger): a foreign key
relates them. Nor are tables that disagree on a value of a shared column. Not when only part of the
keys are found (b19: sales use old and new product codes, the catalog is keyed by the old ones).
"""
from __future__ import annotations

import pandas as pd

from ..config import ENTITY_MERGE_MIN
from .group import SOURCE
from .keys import detect_keys
from .model import KINDS_NUMERIC, Table
from .similarity import align, profile, table_profiles, tokens

REPEAT_MIN = 1.5                     # rows per value for a code column to be a determinant


def _determinants(t: Table) -> list[str]:
    out = []
    for pos, c in enumerate(t.df.columns):
        if c.startswith("_") or t.kinds[c] != "text":
            continue
        s = t.df[c].dropna()
        k = s.nunique()
        if k >= 2 and len(s) / k >= REPEAT_MIN and profile(c, "text", s).code_like:
            out.append((-k, pos, c))
    return [c for *_, c in sorted(out)]      # most distinct first (order before customer), then leftmost


def _dependents(t: Table, x: str) -> list[str]:
    df = t.df
    has_x = df[x].notna()
    deps = []
    for y in df.columns:
        if y in (x, SOURCE) or t.kinds[y] in KINDS_NUMERIC:
            continue
        if df.loc[has_x, y].nunique() <= 1 or df.loc[~has_x, y].notna().any():
            continue                                    # constant, or would be lost where X is empty
        if (df.loc[has_x].groupby(x)[y].nunique() <= 1).all():
            deps.append(y)
    return deps


def entity_name(x: str) -> str:
    """'Mã khách hàng' -> 'khach_hang', 'order_id' -> 'order', 'Số HĐ' -> 'hd'."""
    toks = tokens(x)
    if len(toks) > 1 and toks[0] in ("ma", "so", "id"):
        toks = toks[1:]
    if len(toks) > 1 and toks[-1] in ("id", "code", "ma", "so"):
        toks = toks[:-1]
    return "_".join(toks) or "entity"


def _lost_values(original: pd.DataFrame, parent: pd.DataFrame, child: pd.DataFrame, x: str,
                 deps: list[str]) -> int:
    """Values of the moved columns that the join parent -> child does not give back."""
    rebuilt = parent[[x]].merge(child, on=x, how="left")
    lost = 0
    for d in deps:
        a, b = original[d].reset_index(drop=True), rebuilt[d].reset_index(drop=True)
        lost += int((a.notna() & (a.astype("string") != b.astype("string")).fillna(True)).sum())
    return lost


def split(t: Table, judge=None) -> list[Table]:
    """t (modified in place) followed by the tables split from it, recursively. judge(t, x, deps) ->
    the deps that really belong to X (step 8b, refine.py): the others stay in t."""
    out: list[Table] = []
    done: set[str] = set()
    while True:
        x = next((c for c in _determinants(t) if c not in done), None)
        if x is None:
            break
        done.add(x)
        deps = _dependents(t, x)
        if deps and judge:
            deps = judge(t, x, deps)
        if not deps:
            continue
        original = t.df.copy()
        rows = t.df[t.df[x].notna()]
        child_df = rows[[x] + deps].groupby(x, sort=False).first().reset_index()
        child = Table(name=entity_name(x), df=child_df, kinds={c: t.kinds[c] for c in child_df.columns},
                      sources=t.sources, origin="split", parent=t.name,
                      notes=[f"split from '{t.name}': '{x}' determines " + ", ".join(f"'{d}'" for d in deps)])
        t.project([c for c in t.df.columns if c not in deps])
        t.notes.append(f"moved to '{child.name}': " + ", ".join(f"'{d}'" for d in deps))
        lost = _lost_values(original, t.df, child_df, x, deps)
        t.checks.append({"table": t.name, "check": f"split by '{x}' is lossless (join rebuilds every value)",
                         "ok": lost == 0, "detail": f"{lost} value(s) not rebuilt"})
        out += split(child, judge)
    return [t] + out


def _aligned(master: Table, other: Table) -> tuple[dict, pd.DataFrame, int]:
    """other's columns renamed onto master's, and the number of values the two disagree on."""
    key_m, key_o = master.pk[0], other.pk[0]
    cols_m = [c for c in master.df.columns if c != SOURCE]
    cols_o = [c for c in other.df.columns if c != SOURCE]
    pm = table_profiles(Table("m", master.df[cols_m], master.kinds))
    po = table_profiles(Table("o", other.df[cols_o], other.kinds))
    rename = {key_o: key_m}
    for i, j, _ in align(pm, po):
        if cols_o[j] != key_o and cols_m[i] != key_m:
            rename[cols_o[j]] = cols_m[i]
    for c in cols_o:
        if c not in rename:
            rename[c] = c if c not in master.df.columns else f"{c}_{other.name}"
    o = other.df.rename(columns=rename)
    both = master.df.merge(o, on=key_m, suffixes=("", "__o"))
    conflicts = sum(int((both[c].notna() & both[f"{c}__o"].notna()
                         & (both[c].astype("string") != both[f"{c}__o"].astype("string"))).sum())
                    for c in o.columns if c != key_m and c != SOURCE and f"{c}__o" in both)
    return rename, o, conflicts


def _merge_into(master: Table, other: Table) -> None:
    key_m = master.pk[0]
    rename, o, conflicts = _aligned(master, other)
    for c, new in rename.items():
        if new not in master.kinds:
            master.kinds[new] = other.kinds[c]
    new_keys = int((~o[key_m].isin(master.df[key_m])).sum())
    master.checks.append({"table": master.name, "check": f"merge of '{other.name}' agrees on shared keys",
                          "ok": conflicts == 0, "detail": f"{conflicts} conflicting value(s), the original kept"})
    merged = master.df.set_index(key_m).combine_first(o.set_index(key_m)).reset_index()
    order = list(master.df.columns) + [c for c in merged.columns if c not in master.df.columns]
    master.df = merged[[c for c in order if c != SOURCE] + ([SOURCE] if SOURCE in merged else [])]
    master.kinds = {c: master.kinds.get(c, other.kinds.get(c, "text")) for c in master.df.columns}
    matched = ", ".join(f"'{a}'->'{b}'" for a, b in rename.items() if a != b)
    master.notes.append(f"merged '{other.name}' ({other.origin}) into it: {matched or 'same columns'}; "
                        f"{new_keys} new key(s)")
    master.origin = "merge" if master.origin == "split" else master.origin


def merge_entities(tables: list[Table]) -> list[Table]:
    refused: set[tuple[int, int]] = set()
    while True:
        ents = [t for t in tables if len(t.pk) == 1 and t.kinds[t.pk[0]] == "text"]
        pair = None
        for a in ents:
            for b in ents:
                if a is b:
                    continue
                master, other = sorted((a, b), key=lambda t: (t.origin != "split", t.df.shape[1], t.rows),
                                       reverse=True)
                if not ({"split", "merge"} & {a.origin, b.origin}) or (id(master), id(other)) in refused:
                    continue                          # two tables of their own files: related by a FK
                km, ko = set(master.df[master.pk[0]]), set(other.df[other.pk[0]])
                if len(km & ko) >= 2 and len(km & ko) / len(ko) >= ENTITY_MERGE_MIN:
                    if _aligned(master, other)[2]:
                        refused.add((id(master), id(other)))   # same keys, other values: not one entity
                        continue
                    pair = (master, other)            # (almost) every key of `other` is in `master`
                    break
            if pair:
                break
        if not pair:
            return tables
        master, other = pair
        _merge_into(master, other)
        tables = [t for t in tables if t is not other]
        detect_keys(master)


def normalize(tables: list[Table], judge=None, workers: int = 1) -> list[Table]:
    """workers > 1: the tables are split at the same time (each one alone: its questions to the model
    wait in parallel); the result is the same, in the same order."""
    out: list[Table] = []
    if workers > 1 and judge and len(tables) > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(workers) as pool:
            for part in pool.map(lambda t: split(t, judge), tables):
                out += part
    else:
        for t in tables:
            out += split(t, judge)
    for t in out:
        detect_keys(t)
    return _unique_names(merge_entities(out))


def _unique_names(tables: list[Table]) -> list[Table]:
    """Split tables sharing a name (two 'phieu': purchases, returns) get their parent as prefix."""
    by_name = {t.name: t for t in tables}
    count: dict[str, int] = {}
    for t in tables:
        count[t.name] = count.get(t.name, 0) + 1
    for t in tables:
        if count[t.name] > 1 and t.origin == "split" and t.parent:
            old, t.name = t.name, f"{t.parent}_{t.name}"
            if parent := by_name.get(t.parent):
                parent.notes = [n.replace(f"moved to '{old}'", f"moved to '{t.name}'") for n in parent.notes]
    seen: dict[str, int] = {}
    for t in tables:                                     # anything still equal: a number
        k = seen.get(t.name, 0)
        seen[t.name] = k + 1
        if k:
            t.name = f"{t.name}_{k + 1}"
    return tables
