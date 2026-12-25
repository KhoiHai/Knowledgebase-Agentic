"""Step 7a, Table Consolidation: Grouping -> Path Guidance -> Union Deduplication.

Grouping
    1. tables with the same columns (folded names, same types) are one table (290 invoice PDFs);
    2. groups whose columns match by name or values (similarity.py) are merged when
       - GROUP_FIT_MIN of the columns of *each* table match (a 3-column calendar sharing Date and
         Factory with a 16-column shift log is another table), and
       - its record id (most distinct code column) matches by the *values* (same codes or same code
         shape: 'XF00002' ~ 'XF00007') a column with the same role (repeated per line or unique).
       'Số hóa đơn' ~ 'Đơn số', 'Mã khách hàng' ~ 'Mã đại lý', 'so_don' ~ 'Mã đơn' are merged;
       sales and purchases share Mã hàng / SL / Đơn giá but not their voucher codes (XF… vs PN…),
       a product catalog shares Mã hàng with sales but is unique on it: kept apart. A table
       without any code column (a duty roster, a price quote) merges only if all columns match.
       Rows found in both (same codes on the matched code columns: order, SKU) must carry the same
       numbers (AGREE_MIN): quotes and shipments of the same orders with other quantities stay apart.
Path Guidance
    what differs between the files of a group and is not in the rows becomes a column:
    the date of files whose rows have none (bh_01-07-2025.csv), or _path_date / _path_month when
    the table has no date column; _path_folder (Kho_CanTho, CN_GoVap...).
Union Deduplication
    versions of one file (BanHang_T03_final, BanHang_T03_final_v2): only the latest is kept;
    rows are stacked with their source file (_source); a row repeated in a table of another layout
    (same values on the shared columns, codes included) and filling no other column is dropped: a
    summary sheet that copies the vouchers. Files of the same layout are not compared: branches may reuse the same invoice codes
    (b15: HD00001 in every branch), and true copies were already found by their hash (step 2).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import re
from pathlib import PurePosixPath

import pandas as pd

from ..config import COLUMN_MATCH_MIN, GROUP_FIT_MIN
from ..textnorm import fold, slug, words
from ..ingest.hints import path_hints
from .model import Table
from .similarity import Profile, align, table_profiles, tokens, value_sim

ROLE_RATIO_MAX = 3          # an order id (repeated per line) is not a catalog code (unique)
AGREE_MIN = 0.5             # rows with the same keys in both tables: share that must carry the same values
AGREE_MIN_ROWS = 5

SOURCE = "_source"
MEMBER = "_member"                 # internal: which source table a row comes from


@dataclass
class _Member:
    table: Table
    hints: dict
    mapping: dict[str, str]                       # member column -> group column
    layout: int = 0                               # its exact group (same columns, same types)


@dataclass
class _Group:
    columns: list[str]
    kinds: dict[str, str]
    members: list[_Member]
    matches: list[str] = field(default_factory=list)   # fuzzy column matches, for the review

    @property
    def rows(self) -> int:
        return sum(m.table.rows for m in self.members)

    def stacked(self) -> pd.DataFrame:
        parts = []
        for k, m in enumerate(self.members):
            df = m.table.df.rename(columns=m.mapping)
            df[SOURCE] = m.table.sources[0]
            df[MEMBER] = k
            parts.append(df)
        return pd.concat(parts, ignore_index=True).reindex(columns=self.columns + [SOURCE, MEMBER])

    def profiles(self) -> list[Profile]:
        df = self.stacked()
        return table_profiles(Table("g", df[self.columns], self.kinds))


_VERSION = re.compile(r"(?:[ _\-.]*(?:final|v\d+|ban cuoi|moi nhat|new|old|copy|\(\d+\)))+$")


def _version_key(rel_path: str) -> tuple[str, tuple[int, int]]:
    """'Q1/BanHang_T03_final_v2.docx' -> ('Q1/banhang_t03', (2, 9)): base name, then rank."""
    p = PurePosixPath(rel_path)
    stem = fold(p.stem)
    m = _VERSION.search(stem)
    suffix = m.group(0) if m else ""
    numbers = [int(x) for x in re.findall(r"v(\d+)", suffix)]
    return f"{p.parent}/{stem[:len(stem) - len(suffix)]}", (max(numbers, default=0), len(suffix))


def _latest_versions(g: _Group) -> list[str]:
    """Keep only the latest version of each file of the group; returns notes on what was dropped."""
    by_base: dict[str, list[_Member]] = {}
    for m in g.members:
        by_base.setdefault(_version_key(m.table.sources[0])[0], []).append(m)
    notes, keep = [], []
    for members in by_base.values():
        files = sorted({m.table.sources[0] for m in members}, key=lambda f: _version_key(f)[1])
        latest = files[-1]
        keep += [m for m in members if m.table.sources[0] == latest]
        for old in files[:-1]:
            rows = sum(m.table.rows for m in members if m.table.sources[0] == old)
            notes.append(f"older version '{old}' ({rows} rows) superseded by '{latest}'")
    g.members = keep
    return notes


def _signature(t: Table) -> tuple:
    return tuple(sorted((fold(c), k) for c, k in t.kinds.items()))


def _exact_groups(sources: list[tuple[Table, dict]]) -> list[_Group]:
    groups: dict[tuple, _Group] = {}
    for t, src in sources:
        key = _signature(t)
        if key not in groups:
            groups[key] = _Group(list(t.df.columns), dict(t.kinds), [])
        g = groups[key]
        by_fold = {fold(c): c for c in g.columns}
        g.members.append(_Member(t, src.get("hints", {}), {c: by_fold[fold(c)] for c in t.df.columns},
                                 layout=list(groups).index(key)))
    return list(groups.values())


def _norm(s: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(s):
        return s.astype("float64").round(2).astype("string")
    return s.astype("string").str.strip().str.casefold()


def _agree(a: _Group, b: _Group, pairs) -> bool:
    """Rows of both tables with the same keys (the matched code columns: order, SKU) must carry the
    same numbers on the other matched columns. A quote and a shipment of the same order and SKU
    with another quantity are two facts, not one table (mfg: 48 of 48 quantities differ)."""
    da, db = a.stacked(), b.stacked()
    pa, pb = a.profiles(), b.profiles()
    own = [(i, j) for i, j, _ in pairs if not a.columns[i].startswith("_")]
    keys = [(a.columns[i], b.columns[j]) for i, j in own if pa[i].code_like and pb[j].code_like]
    rest = [(a.columns[i], b.columns[j]) for i, j in own if not (pa[i].code_like and pb[j].code_like)
            and a.kinds[a.columns[i]] != "text"]                  # the numbers and dates
    if not keys or not rest:
        return True
    left = pd.DataFrame({f"k{n}": _norm(da[x]) for n, (x, _) in enumerate(keys)}
                        | {f"v{n}": _norm(da[x]) for n, (x, _) in enumerate(rest)})
    right = pd.DataFrame({f"k{n}": _norm(db[y]) for n, (_, y) in enumerate(keys)}
                         | {f"v{n}": _norm(db[y]) for n, (_, y) in enumerate(rest)})
    on = [f"k{n}" for n in range(len(keys))]
    left, right = left.dropna(subset=on).drop_duplicates(on), right.dropna(subset=on).drop_duplicates(on)
    both = left.merge(right, on=on, suffixes=("_a", "_b"))
    if len(both) < AGREE_MIN_ROWS:
        return True                                   # too few common rows to say
    same = pd.Series(True, index=both.index)
    for n in range(len(rest)):
        x, y = both[f"v{n}_a"], both[f"v{n}_b"]
        same &= (x == y).fillna(False) | x.isna() | y.isna()
    return same.mean() >= AGREE_MIN


def _try_merge(a: _Group, b: _Group) -> bool:
    """Merge b into a when they are the same table; returns False if not."""
    pa, pb = a.profiles(), b.profiles()
    pairs = align(pa, pb)
    own = [p for p in pairs if not pa[p[0]].name.startswith("_")]   # _title, _sheet: our own columns
    # both tables must be mostly the same columns: a 3-column calendar matching 2 of the 16 columns
    # of a shift log, or a 4-column quote matching 4 of the 8 of a shipment register, is another table
    width = max(sum(not p.name.startswith("_") for p in x) for x in (pa, pb))
    if len(own) / max(width, 1) < GROUP_FIT_MIN:
        return False
    narrow, wide, side = (pa, pb, 0) if len(pa) <= len(pb) else (pb, pa, 1)
    codes = [i for i, p in enumerate(narrow) if p.code_like]
    if not codes and len(pairs) < len(narrow):      # no id to vouch for it: every column must match
        return False
    if codes:
        rid = max(codes, key=lambda i: narrow[i].distinct_ratio)
        other = next((p[1 - side] for p in pairs if p[side] == rid), None)
        if other is None:
            return False
        x, y = narrow[rid], wide[other]
        ratio = max(x.distinct_ratio, y.distinct_ratio) / max(min(x.distinct_ratio, y.distinct_ratio), 1e-9)
        if value_sim(x, y) < COLUMN_MATCH_MIN or ratio > ROLE_RATIO_MAX:
            return False
    if not _agree(a, b, pairs):
        return False
    rename = {b.columns[j]: a.columns[i] for i, j, _ in pairs}
    for i, j, score in pairs:
        if fold(a.columns[i]) != fold(b.columns[j]):
            a.matches.append(f"'{b.columns[j]}' -> '{a.columns[i]}' ({score:.2f})")
        if a.kinds[a.columns[i]] != b.kinds[b.columns[j]] and "float" in (a.kinds[a.columns[i]], b.kinds[b.columns[j]]):
            a.kinds[a.columns[i]] = "float"
    for c in b.columns:
        if c not in rename:
            name = c if c not in a.columns else f"{c}_2"
            rename[c] = name
            a.columns.append(name)
            a.kinds[name] = b.kinds[c]
    for m in b.members:
        a.members.append(_Member(m.table, m.hints, {k: rename[v] for k, v in m.mapping.items()}, m.layout))
    a.matches += b.matches
    return True


_PERIOD_WORD = re.compile(r"(?:19|20)\d\d(?:h[12]|q[1-4])?|q[1-4]|h[12]|t\d{1,2}|\d{1,2}t|\d{1,2}")


def without_period(name: str) -> str:
    """The period is a column (step 7b), not part of a table's name: 'sobanhang_caphemoc_t3_t5_2026'
    -> 'sobanhang_caphemoc', 'annual_2025' -> 'annual', 'phieu_tra_hang_2025' -> 'phieu_tra_hang'.
    A name that is only a period is kept."""
    kept = [w for w in name.split("_") if not _PERIOD_WORD.fullmatch(w)]
    return "_".join(kept) if kept else name


def _group_name(g: _Group) -> str:
    names = Counter(m.table.name for m in g.members)
    if len(names) == 1:
        return next(iter(names))
    files = {m.table.sources[0] for m in g.members}
    if len(files) == 1:                                  # sheets of one workbook: the file name
        return slug(words(PurePosixPath(files.pop()).stem))
    # words every member's name has, numbers and version words aside: 'bom_17_final',
    # 'bom_18_final' -> 'bom'; 'quote_1' ... 'quote_48' -> 'quote'
    noise = re.compile(r"\d+|v\d+|final|new|old|copy")
    kept = [[w for w in n.split("_") if not noise.fullmatch(w)] for n in names]
    common = [w for w in kept[0] if all(w in k for k in kept[1:])]
    if common:
        return "_".join(common)
    folders = [m.hints.get("folders", []) for m in g.members]
    common = []
    for parts in zip(*folders):
        if len(set(parts)) > 1:
            break
        common.append(parts[0])
    named = [p for p in common if not any(ch.isdigit() for ch in p)]
    return slug(words(named[-1])) if named else names.most_common(1)[0][0]


def _deduplicate(df: pd.DataFrame, g: _Group, codes: set[str]) -> tuple[pd.DataFrame, int]:
    """Drop rows that repeat, on the columns both files fill, a row of an earlier file of the group."""
    order = sorted(range(len(g.members)), key=lambda k: -g.members[k].table.df.notna().any().sum())
    keep = pd.Series(True, index=df.index)
    taken = pd.Series(False, index=df.index)            # rows of the source tables already taken
    for k in order:
        rows = df[MEMBER] == k
        layout = df[MEMBER].map(lambda i: g.members[i].layout)
        earlier = taken & (layout != g.members[k].layout)       # only against another layout
        if earlier.any():
            shared = [c for c in g.columns if df.loc[rows, c].notna().any() and df.loc[earlier, c].notna().any()]
            if len(shared) >= 2 and codes & set(shared):
                key = pd.util.hash_pandas_object(df[shared].astype("string").fillna("\x00"), index=False)
                extra = [c for c in g.columns if c not in shared and not c.startswith("_")]
                bare = df[extra].isna().all(axis=1) if extra else pd.Series(True, index=df.index)
                # a row that also fills a column the other layout lacks (calendar: Working) is not a copy
                keep &= ~(rows & bare & key.isin(set(key[earlier])))
        taken |= rows & keep
    return df[keep].drop(columns=MEMBER).reset_index(drop=True), int((~keep).sum())


_PERIOD = re.compile(r"(?:(?:q|t|thang|quy|tuan|w) ?)?\d{1,4}(?: \d{1,4})*")


def _is_period(folder: str) -> bool:
    """'2025', '07', 'Q1', 'T01', 'Thang11_2025', '2025-10', '12.2025' (not 'CN_Q1', a district)."""
    return bool(_PERIOD.fullmatch(words(folder))) or any(k in path_hints(f"{folder}/x") for k in ("date", "month"))


def _path_columns(df: pd.DataFrame, g: _Group) -> list[str]:
    files = {m.table.sources[0]: m.hints for m in g.members}
    if len(files) < 2:
        return []
    added = []
    dates = [c for c, k in g.kinds.items() if k in ("date", "datetime") and c in df]
    if dates:                                       # files whose rows carry no date: the path has it
        d = dates[0]
        missing = [f for f, h in files.items() if h.get("date") and df.loc[df[SOURCE] == f, d].isna().all()]
        if missing:
            rows = df[SOURCE].isin(missing)
            df.loc[rows, d] = pd.to_datetime(df.loc[rows, SOURCE].map({f: files[f]["date"] for f in missing}))
            added.append(f"'{d}' of {len(missing)} file(s)")
    else:
        for key in ("date", "month", "quarter"):
            if all(h.get(key) for h in files.values()):
                name = f"_path_{key}"
                df[name] = df[SOURCE].map({f: h[key] for f, h in files.items()})
                g.kinds[name] = "text"
                if key == "date":
                    df[name] = pd.to_datetime(df[name])
                    g.kinds[name] = "date"
                added.append(name)
                break
    folders = {f: h.get("folders", []) for f, h in files.items()}
    depth = min(len(v) for v in folders.values())
    varying = [i for i in range(depth)
               if len({v[i] for v in folders.values()}) > 1 and not any(_is_period(v[i]) for v in folders.values())]
    if varying:
        df["_path_folder"] = df[SOURCE].map({f: "/".join(v[i] for i in varying) for f, v in folders.items()})
        g.kinds["_path_folder"] = "text"
        added.append("_path_folder")
    return added


def _day_to_date(df: pd.DataFrame, g: _Group) -> str | None:
    """A day-of-month column ('ngay' = 1..31) + the month from the path -> a full date."""
    if "_path_month" not in df:
        return None
    for c, k in g.kinds.items():
        if k == "int" and set(tokens(c)) & {"ngay", "day"} and df[c].dropna().between(1, 31).all():
            df["_path_date"] = pd.to_datetime(df["_path_month"] + "-" + df[c].astype("Int64").astype(str).str.zfill(2),
                                              errors="coerce")
            g.kinds["_path_date"] = "date"
            return f"'_path_date' = '_path_month' + day '{c}'"
    return None


def _scale_notes(df: pd.DataFrame, g: _Group) -> list[str]:
    """A numeric column whose files differ by ~x1000 (prices in nghìn đồng): flagged for the review."""
    notes = []
    for c, k in g.kinds.items():
        if k in ("int", "float") and c in df:
            med = df.groupby(SOURCE)[c].median().dropna()
            med = med[med > 0]
            if len(med) > 1 and med.max() / med.min() >= 500:
                notes.append(f"scale of '{c}' differs x{med.max() / med.min():.0f} between files "
                             f"(e.g. '{med.idxmin()}'): unit to check")
    return notes


def consolidate(sources: list[tuple[Table, dict]]) -> tuple[list[Table], dict]:
    """Source tables -> one table per group. Returns the tables and the row accounting."""
    groups = sorted(_exact_groups(sources), key=lambda g: -g.rows)
    merged: list[_Group] = []
    for g in groups:
        if not any(_try_merge(m, g) for m in merged):
            merged.append(g)

    tables, used = [], set()
    rows_in = sum(t.rows for t, _ in sources)
    dropped_total = 0
    superseded = 0
    for g in merged:
        before = g.rows
        versions = _latest_versions(g)
        superseded += before - g.rows
        df = g.stacked()
        codes = {p.name for p in g.profiles() if p.code_like}
        df, dropped = _deduplicate(df, g, codes)
        dropped_total += dropped
        notes = [f"{len(g.members)} source table(s), {len({m.table.sources[0] for m in g.members})} file(s)"]
        notes += versions
        if g.matches:
            notes.append("columns matched: " + "; ".join(dict.fromkeys(g.matches)))
        if dropped:
            notes.append(f"{dropped} row(s) repeated in another file dropped")
        if added := _path_columns(df, g):
            notes.append("from the path: " + ", ".join(added))
        if day := _day_to_date(df, g):
            notes.append(day)
        notes += _scale_notes(df, g)
        name = base = without_period(_group_name(g))
        k = 1
        while name in used:
            k += 1
            name = f"{base}_{k}"
        used.add(name)
        cols = [c for c in df.columns if c != SOURCE] + [SOURCE]
        kinds = {**{c: g.kinds[c] for c in cols if c != SOURCE}, SOURCE: "text"}
        tables.append(Table(name=name, df=df[cols], kinds=kinds,
                            sources=sorted({m.table.sources[0] for m in g.members}),
                            origin="union" if len(g.members) > 1 else "file", notes=notes))
    rows_out = sum(t.rows for t in tables)
    return tables, {"rows_in": rows_in, "rows_out": rows_out, "deduplicated": dropped_total,
                    "superseded": superseded}
