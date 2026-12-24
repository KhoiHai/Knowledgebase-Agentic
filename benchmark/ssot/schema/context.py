"""Step 7b, Context Interpretation: what the sheet name, the title or the folder of a file says
about its rows becomes a typed, named column, or is dropped when the rows already say it.

The context columns of steps 1-7a are _sheet, _title, _path_folder, _path_month, _path_date. Each is
decided once per consolidated table, only on what is certain; the rest is kept as it is (ambiguous):

    empty, or constant on the table, or the only sheet of each file  -> lineage only, dropped
    a period (periods.py: 'T10', 'Tuần 1 (01.07-06.07)', title 'THÁNG 07/2025', '2025-11')
        the table has a date column  -> every date checked inside its row's period, then dropped
        no date column               -> a typed column 'Tháng' (date of the 1st) / 'Quý' / 'Kỳ'
    a day-of-month column + _path_date (b14 'ngay' = 1..31) -> the day column becomes the full date
    an entity (a folder or sheet per branch, warehouse, supplier)
        one-to-one with a column of the same table (Kho_CanTho <-> 'Kho Cần Thơ')  -> dropped
        every value is a value of a column elsewhere ('Quan1' ~ 'Quận 1' of nhanvien.'Chi nhánh')
                                     -> that column's name and spelling
        a known prefix tag (CN_, Kho_, NCC_) -> named by the tag, accents restored when the
                                     words occur, spelled one way only, in the business's data
        otherwise                    -> kept as it is, unresolved

A dropped sheet that varied within a file goes into the lineage: _source = 'file.xlsx#Sheet'.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
import pandas as pd

from ..ingest.hints import path_hints
from ..textnorm import fold, slug, split_camel
from .describe import Glossary
from .group import SOURCE
from .model import Table
from .periods import Period, extract

CONTEXT = ("_sheet", "_title", "_path_folder", "_path_month", "_path_quarter", "_path_date")
TAGS = {"cn": "Chi nhánh", "chi nhanh": "Chi nhánh", "kho": "Kho", "ncc": "Nhà cung cấp",
        "ch": "Cửa hàng", "cua hang": "Cửa hàng", "pb": "Phòng ban", "khu vuc": "Khu vực", "kv": "Khu vực"}
LINK_MAX_VALUES = 100                  # a column linked to must be a category, not free text
NGRAM_MAX = 5
SAMPLE = 6


@dataclass
class Decision:
    table: str
    column: str                        # the context column
    kind: str                          # lineage | period | day | entity
    action: str                        # dropped | typed | linked | named | kept
    result: str | None = None          # the new column
    reason: str = ""
    values: list[list] = field(default_factory=list)     # [raw, interpreted, rows]
    certain: bool = True

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()}


@dataclass
class _Business:
    snake: bool                                      # column names in snake_case (b14, b16...)
    columns: dict[str, dict[str, str]]               # categorical text column -> folded -> value
    spelling: dict[str, Counter]                     # folded n-gram -> spellings seen
    glossary: Glossary


def _business(tables: list[Table], glossary: Glossary) -> _Business:
    names = [c for t in tables for c in t.df.columns if not c.startswith("_")]
    snake = sum(bool(re.fullmatch(r"[a-z0-9_]+", c)) for c in names) >= 0.7 * max(len(names), 1)
    columns, spelling = {}, {}
    for t in tables:
        for c, k in t.kinds.items():
            if k != "text" or c.startswith("_"):
                continue
            values = t.df[c].dropna().astype(str).unique()
            if len(values) <= LINK_MAX_VALUES:
                columns.setdefault(c, {}).update({fold(v): v for v in values})
            for v in values[:5000]:
                toks = re.findall(r"[^\W_]+", v)
                for n in range(1, min(NGRAM_MAX, len(toks)) + 1):
                    for i in range(len(toks) - n + 1):
                        gram = " ".join(toks[i:i + n])
                        spelling.setdefault(fold(gram), Counter())[gram] += 1
    return _Business(snake, columns, spelling, glossary)


def _name(b: _Business, label: str) -> str:
    return slug(label) if b.snake else label


def _date_columns(t: Table) -> list[str]:
    return [c for c, k in t.kinds.items() if k in ("date", "datetime") and not c.startswith("_")]


# ---------------------------------------------------------------- lineage

def _one_per_file(t: Table, col: str) -> bool:
    """Every file of the table has a single value of col: the file already says it."""
    return bool(t.df.groupby(SOURCE)[col].nunique(dropna=False).le(1).all())


def _lineage(t: Table, col: str) -> None:
    """A sheet that varies within a file goes into _source before the column is dropped."""
    if col == "_sheet" and not _one_per_file(t, col):
        sheet = t.df[col].astype("string")
        t.df[SOURCE] = (t.df[SOURCE].astype("string") + ("#" + sheet).fillna("")).astype(object)


def _drop(t: Table, col: str) -> None:
    _lineage(t, col)
    t.project([c for c in t.df.columns if c != col])


def _replace(t: Table, col: str, name: str, values: pd.Series, kind: str) -> None:
    """Put the new column where the context column was."""
    _lineage(t, col)
    cols = list(t.df.columns)
    t.df[name] = values
    t.kinds[name] = kind
    cols[cols.index(col)] = name
    t.project([c for c in dict.fromkeys(cols)])


# ---------------------------------------------------------------- periods

def _year(source: str) -> int | None:
    return path_hints(source).get("year")


def _periods(t: Table, col: str) -> tuple[pd.Series, dict, dict]:
    """Per row: its period or None; per (value, year): (period, rest); rows per value."""
    keys = pd.Series(list(zip(t.df[col], t.df[SOURCE].map(_year))), index=t.df.index)
    parsed = {}
    for value, year in keys[t.df[col].notna()].unique():
        parsed[(value, year)] = extract(value, year)
    per_row = keys.map(lambda k: parsed.get(k, (None, ""))[0])
    return per_row, parsed, t.df[col].value_counts().to_dict()


def _file_period(source: str) -> Period | None:
    h = path_hints(source)
    for key in ("month", "quarter"):
        if h.get(key):
            return extract(h[key].replace("-Q", " q"), h.get("year"))[0] if key == "quarter" \
                else extract(h[key])[0]
    return None


def _period(t: Table, col: str, b: _Business, out: list[Decision]) -> bool:
    per_row, parsed, counts = _periods(t, col)
    filled = t.df[col].notna()
    if not filled.any() or per_row[filled].isna().all():
        return False
    # values without a period must be lineage (the only sheet of their file), and the text left
    # beside the periods must say nothing that varies ('NHÀ SÁCH TRI THỨC — BÁN HÀNG')
    no_period = filled & per_row.isna()
    if no_period.any():
        files = set(t.df.loc[no_period, SOURCE])
        if t.df[t.df[SOURCE].isin(files)].groupby(SOURCE)[col].nunique(dropna=False).gt(1).any():
            return False
    rests = {r for (p, r) in parsed.values() if p and r}
    if len(rests) > 1:
        return False
    values = [[str(v), p.label if p else None, int(counts.get(v, 0))] for (v, _), (p, _) in parsed.items()][:SAMPLE]
    dates = _date_columns(t)
    has = filled & per_row.notna()
    if dates:
        d = pd.to_datetime(t.df[dates[0]])
        check = has & d.notna()
        start = per_row[check].map(lambda p: pd.Timestamp(p.start))
        end = per_row[check].map(lambda p: pd.Timestamp(p.end) + pd.Timedelta(days=1))
        inside = (d[check] >= start) & (d[check] < end)
        n, ok = int(check.sum()), int(inside.sum())
        t.checks.append({"table": t.name, "check": f"dates of '{dates[0]}' inside the period of '{col}'",
                         "ok": ok == n, "detail": f"{ok}/{n} rows", "context": True, "rows": n, "inside": ok})
        if ok != n:
            out.append(Decision(t.name, col, "period", "kept", None,
                                f"{n - ok} row(s) dated outside the period of their {col[1:]}: kept for review",
                                values, certain=False))
            return True
        _drop(t, col)
        out.append(Decision(t.name, col, "period", "dropped", None,
                            f"every '{dates[0]}' lies in the period of its {col[1:]} ({ok}/{n} rows)", values))
        return True
    grains = {p.grain for p in per_row[has]}
    if no_period.any() and not has.all():
        return False                                          # some rows would have no period
    label, kind = ("Tháng", "date") if grains == {"month"} else ("Quý", "text") if grains == {"quarter"} else ("Kỳ", "text")
    name = _name(b, label)
    if name in t.df:
        return False
    series = per_row.map(lambda p: pd.Timestamp(p.start) if p else pd.NaT) if kind == "date" \
        else per_row.map(lambda p: p.label if p else None).astype(object)
    within = [(_file_period(s), p) for s, p in zip(t.df.loc[has, SOURCE], per_row[has])]
    within = [(f, p) for f, p in within if f]
    if within:
        ok = sum(f.start <= p.start and p.end <= f.end for f, p in within)
        t.checks.append({"table": t.name, "check": f"periods of '{col}' inside the period of their file",
                         "ok": ok == len(within), "detail": f"{ok}/{len(within)} rows", "context": True})
    _replace(t, col, name, series, kind)
    out.append(Decision(t.name, col, "period", "typed", name,
                        f"no date column: the period of each {col[1:]} becomes '{name}'", values))
    return True


def _day(t: Table, b: _Business, out: list[Decision]) -> bool:
    """b14: _path_date was built from the month of the folder + a day-of-month column."""
    if "_path_date" not in t.df:
        return False
    full = pd.to_datetime(t.df["_path_date"])
    for c, k in t.kinds.items():
        if k == "int" and not c.startswith("_") and t.df[c].notna().any() \
                and (t.df[c].dropna().astype(int) == full[t.df[c].notna()].dt.day).all():
            cols = [x for x in t.df.columns if x != "_path_date"]
            t.df[c] = full
            t.kinds[c] = "date"
            t.project(cols)
            out.append(Decision(t.name, "_path_date", "day", "typed", c,
                                f"'{c}' was the day of the month: with the month of the folder it is a date",
                                [[f"{c}={d.day}", d.date().isoformat(), 1] for d in full.dropna().unique()[:SAMPLE]]))
            return True
    if not _date_columns(t):
        name = _name(b, "Ngày")
        if name not in t.df:
            _replace(t, "_path_date", name, full, "date")
            out.append(Decision(t.name, "_path_date", "day", "typed", name, "the date in the file name",
                                [[d.date().isoformat(), d.date().isoformat(), 1] for d in full.dropna().unique()[:SAMPLE]]))
            return True
    return False


# ---------------------------------------------------------------- entities

def _tokens(value: str) -> list[str]:
    s = re.sub(r"(?<=[^\W\d_]{2})(?=\d)|(?<=\d)(?=[^\W\d_])", " ", split_camel(str(value)))
    return [x for x in re.split(r"[\s_\-./]+", s) if x]


def _tag(values: list[str]) -> str | None:
    """A first word shared by most values and known as a prefix tag ('CN_', 'Kho_')."""
    firsts = Counter(fold(_tokens(v)[0]) for v in values if len(_tokens(v)) > 1)
    if firsts:
        word, n = firsts.most_common(1)[0]
        if n >= max(2, len(values) / 2) and word in TAGS:
            return word
    return None


def _strip(value: str, tag: str | None) -> list[str]:
    toks = _tokens(value)
    return toks[1:] if tag and len(toks) > 1 and fold(toks[0]) == tag else toks


def _respell(b: _Business, toks: list[str]) -> tuple[str, bool]:
    """'Binh Thanh' -> 'Bình Thạnh' when the business writes those words one way only."""
    plain = " ".join(toks)
    seen = b.spelling.get(fold(plain))
    if seen and len(seen) == 1:
        return next(iter(seen)), True
    return plain, False


def _redundant(t: Table, col: str) -> str | None:
    """A column of the same table in one-to-one correspondence with col on every row."""
    rows = t.df[col].notna()
    for c, k in t.kinds.items():
        if c == col or c.startswith("_") or k != "text":
            continue
        n = t.df.loc[rows, c].nunique()
        if t.df.loc[rows, c].isna().any() or n < 2 or n == rows.sum():     # a category, not a row id
            continue
        pairs = t.df.loc[rows, [col, c]].drop_duplicates()
        if pairs[col].is_unique and pairs[c].is_unique:
            return c
    return None


def _entity(t: Table, col: str, b: _Business, out: list[Decision]) -> bool:
    raw = [str(v) for v in t.df[col].dropna().unique()]
    if len(raw) < 2:
        return False
    counts = t.df[col].value_counts().to_dict()
    if c := _redundant(t, col):
        pairs = t.df[[col, c]].dropna().drop_duplicates()
        values = [[str(r[col]), str(r[c]), int(counts[r[col]])] for _, r in pairs.head(SAMPLE).iterrows()]
        t.checks.append({"table": t.name, "check": f"'{col}' one-to-one with '{c}'", "ok": True,
                         "detail": f"{len(pairs)} values, {int(t.df[col].notna().sum())} rows", "context": True})
        _drop(t, col)
        out.append(Decision(t.name, col, "entity", "dropped", c, f"says the same as '{c}' on every row", values))
        return True
    tag = _tag(raw)
    stripped = {v: _strip(v, tag) for v in raw}
    links = []
    for name, folded in b.columns.items():
        if name in t.df:
            continue
        hit = {v: folded.get(fold(" ".join(s))) or folded.get(fold(" ".join(_tokens(v)))) for v, s in stripped.items()}
        if all(hit.values()):
            links.append((name, hit))
    names = {n for n, _ in links}
    if links and (len(names) == 1 or tag and TAGS[tag] in names):
        name, hit = next((n, h) for n, h in links if len(names) == 1 or n == TAGS[tag])
        new = _name(b, name) if name not in t.df else name
        _replace(t, col, new, t.df[col].map(hit), "text")
        out.append(Decision(t.name, col, "entity", "linked", new,
                            f"every value is a value of '{name}' elsewhere in the data: its name and spelling",
                            [[v, hit[v], int(counts[v])] for v in raw[:SAMPLE]]))
        return True
    if tag:
        spelled = {v: _respell(b, s) for v, s in stripped.items()}
        name = _name(b, TAGS[tag])
        if name in t.df:
            return False
        unsure = [v for v, (_, sure) in spelled.items() if not sure]
        _replace(t, col, name, t.df[col].map({v: s for v, (s, _) in spelled.items()}), "text")
        out.append(Decision(t.name, col, "entity", "named", name,
                            f"prefix '{tag.upper()}_' = {TAGS[tag]}"
                            + (f"; accents not found in the data for {len(unsure)} value(s), kept as written" if unsure else ""),
                            [[v, spelled[v][0], int(counts[v])] for v in raw[:SAMPLE]], certain=not unsure))
        return True
    return False


# ---------------------------------------------------------------- driver

def _describe(d: Decision, b: _Business) -> None:
    if b.glossary and d.kind == "entity":
        notes = [f"{raw}: {'; '.join(m)}" for raw, *_ in d.values if (m := b.glossary.value(raw))]
        if notes:
            d.reason += " | description: " + " / ".join(notes)


def _lineage_only(t: Table, col: str, why: str, out: list[Decision]) -> None:
    sample = [[str(v), None, int(n)] for v, n in t.df[col].value_counts(dropna=False).head(SAMPLE).items()]
    _drop(t, col)
    out.append(Decision(t.name, col, "lineage", "dropped", None, why, sample))


def interpret(tables: list[Table], glossary: Glossary | None = None) -> tuple[list[Table], list[dict]]:
    """Context columns of the consolidated tables -> typed columns or nothing. Returns the tables
    (changed in place) and one decision per context column."""
    b = _business(tables, glossary or Glossary())
    decisions: list[Decision] = []
    for t in tables:
        _day(t, b, decisions)
        for col in [c for c in CONTEXT if c in t.df]:
            values = t.df[col].dropna()
            if values.nunique() <= 1 or _period(t, col, b, decisions):
                if values.nunique() <= 1:
                    _lineage_only(t, col, "empty" if values.empty else "the same on every row", decisions)
                continue
            if col in ("_sheet", "_title") and _one_per_file(t, col):
                _lineage_only(t, col, "one value per file: the file says it", decisions)
                continue
            if _entity(t, col, b, decisions):
                continue
            sample = [[str(v), None, int(n)] for v, n in values.value_counts().head(SAMPLE).items()]
            decisions.append(Decision(t.name, col, "unknown", "kept", col,
                                      "no period, no matching column, no known prefix: kept as it is",
                                      sample, certain=False))
        t.notes += [f"context '{d.column}': {d.action}" + (f" -> '{d.result}'" if d.result else "") + f" ({d.reason})"
                    for d in decisions if d.table == t.name]
    for d in decisions:
        _describe(d, b)
    return tables, [d.to_dict() for d in decisions]


def descriptions(tables: list[Table], glossary: Glossary) -> tuple[dict, dict]:
    """Column descriptions by name, table descriptions by table, from the glossary."""
    if not glossary:
        return {}, {}
    cols = {c: m for t in tables for c in t.df.columns if not c.startswith("_") and (m := glossary.column(c))}
    tabs = {}
    for t in tables:
        found = []
        for s in t.sources:
            found += glossary.path(path_hints(s)["folders"])
        if found:
            tabs[t.name] = list(dict.fromkeys(found))
    return {c: " / ".join(m) for c, m in cols.items()}, {t: " / ".join(m) for t, m in tabs.items()}


__all__ = ["interpret", "descriptions"]
