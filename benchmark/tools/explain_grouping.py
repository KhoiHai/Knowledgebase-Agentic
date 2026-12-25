"""Evidence of step 7a for a few cases, as JSON for the explainer page (tools/grouping_explainer.html).

    .venv/bin/python tools/explain_grouping.py <out.json> <case>=<storage>:<file substring> ...

For each case: the groups of the same header that end up in the table holding the file, every merge
between them with the numbers each rule looked at (column pairs and scores, fit, record id, value
match, role ratio), the stacked rows (a few per group), the rows the deduplication dropped next to
the row that 'matched' them, and the tables step 8a made of the result.
It replays group.py with the same functions; nothing of the pipeline is changed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

from ssot.config import COLUMN_MATCH_MIN, GROUP_FIT_MIN
from ssot.schema.group import MEMBER, ROLE_RATIO_MAX, SOURCE, _exact_groups, _latest_versions, _try_merge
from ssot.schema.load import load_tables
from ssot.schema.similarity import align, name_sim, value_sim

SAMPLE = 3


def _cell(v):
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat()
    if hasattr(v, "item"):
        v = v.item()
    return v if isinstance(v, (int, float, str)) else str(v)


def _label(g) -> dict:
    files = sorted({m.table.sources[0] for m in g.members})
    return {"files": len(files), "examples": files[:3], "rows": g.rows, "columns": list(g.columns)}


def _evidence(a, b) -> dict:
    """The numbers _try_merge(a, b) decides on (computed before the merge changes a)."""
    pa, pb = a.profiles(), b.profiles()
    pairs = align(pa, pb)
    own = [p for p in pairs if not pa[p[0]].name.startswith("_")]
    width = max(sum(not p.name.startswith("_") for p in x) for x in (pa, pb))
    narrow, wide, side = (pa, pb, 0) if len(pa) <= len(pb) else (pb, pa, 1)
    codes = [i for i, p in enumerate(narrow) if p.code_like]
    out = {
        "pairs": [{"a": pa[i].name, "b": pb[j].name, "score": s,
                   "name": round(name_sim(pa[i].name, pb[j].name), 2), "values": round(value_sim(pa[i], pb[j]), 2)}
                  for i, j, s in pairs if not pa[i].name.startswith("_")],
        "unmatched_a": [p.name for k, p in enumerate(pa) if k not in {i for i, _, _ in pairs} and not p.name.startswith("_")],
        "unmatched_b": [p.name for k, p in enumerate(pb) if k not in {j for _, j, _ in pairs} and not p.name.startswith("_")],
        "fit": round(len(own) / max(width, 1), 3), "fit_min": GROUP_FIT_MIN, "narrow": "b" if side == 1 else "a",
        "column_min": COLUMN_MATCH_MIN, "ratio_max": ROLE_RATIO_MAX,
    }
    if codes:
        rid = max(codes, key=lambda i: narrow[i].distinct_ratio)
        other = next((p[1 - side] for p in pairs if p[side] == rid), None)
        x = narrow[rid]
        out["rid"] = {"column": x.name, "distinct": len(x.values), "distinct_ratio": round(x.distinct_ratio, 4),
                      "top": sorted(map(str, x.values))[:5]}
        if other is not None:
            y = wide[other]
            ratio = max(x.distinct_ratio, y.distinct_ratio) / max(min(x.distinct_ratio, y.distinct_ratio), 1e-9)
            out["rid"].update(match=y.name, value_sim=round(value_sim(x, y), 3), ratio=round(ratio, 2),
                              match_distinct=len(y.values), overlap=len(set(map(str, x.values)) & set(map(str, y.values))))
    else:
        out["rid"] = None
    return out


def _dedup_trace(df: pd.DataFrame, g, codes: set[str]) -> list[dict]:
    """Same logic as group._deduplicate, keeping what each dropped row was matched with."""
    order = sorted(range(len(g.members)), key=lambda k: -g.members[k].table.df.notna().any().sum())
    keep = pd.Series(True, index=df.index)
    taken = pd.Series(False, index=df.index)
    out = []
    layout = df[MEMBER].map(lambda i: g.members[i].layout)
    for k in order:
        rows = df[MEMBER] == k
        earlier = taken & (layout != g.members[k].layout)
        if earlier.any():
            shared = [c for c in g.columns if df.loc[rows, c].notna().any() and df.loc[earlier, c].notna().any()]
            if len(shared) >= 2 and codes & set(shared):
                key = pd.util.hash_pandas_object(df[shared].astype("string").fillna("\x00"), index=False)
                first = {h: i for i, h in key[earlier].items()}
                extra = [c for c in g.columns if c not in shared and not c.startswith("_")]
                bare = df[extra].isna().all(axis=1) if extra else pd.Series(True, index=df.index)
                hit = rows & bare & key.isin(set(first))
                for i in df.index[hit]:
                    out.append({"dropped": i, "kept": first[key[i]], "shared": shared})
                keep &= ~hit
        taken |= rows & keep
    return out


def _row(df: pd.DataFrame, i, cols) -> dict:
    return {c: _cell(df.at[i, c]) for c in cols}


def case(storage: Path, needle: str) -> dict:
    sources = load_tables(storage)
    groups = sorted(_exact_groups(sources), key=lambda g: -g.rows)
    merged, events, labels = [], [], {}
    for g in groups:
        labels[id(g)] = _label(g)
        for m in merged:
            ev = _evidence(m, g)
            before = _label(m)
            if _try_merge(m, g):
                events.append({"into": before, "group": labels[id(g)], **ev})
                break
        else:
            merged.append(g)
    target = next(g for g in merged if any(needle in m.table.sources[0] for m in g.members))
    first = labels[id(target)]                       # the group the others were merged into
    mine = [e for e in events if any(f in {m.table.sources[0] for m in target.members} for f in e["group"]["examples"])]
    _latest_versions(target)
    df = target.stacked()
    codes = {p.name for p in target.profiles() if p.code_like}
    trace = _dedup_trace(df, target, codes)
    cols = [c for c in target.columns if not c.startswith("_")]
    stacked = []
    by_layout: dict[int, list] = {}
    for k, m in enumerate(target.members):
        by_layout.setdefault(m.layout, []).append(k)
    for layout, ks in by_layout.items():
        idx = df.index[df[MEMBER].isin(ks)]
        stacked.append({"layout": layout, "files": len({target.members[k].table.sources[0] for k in ks}),
                        "rows": int(len(idx)), "original": list(target.members[ks[0]].table.df.columns),
                        "mapping": target.members[ks[0]].mapping,
                        "sample": [_row(df, i, cols + [SOURCE]) for i in idx[:SAMPLE]]})
    dropped = [{"dropped": _row(df, t["dropped"], cols + [SOURCE]), "kept": _row(df, t["kept"], cols + [SOURCE]),
                "shared": [c for c in t["shared"] if not c.startswith("_")]} for t in trace]
    lost = {}
    for t in trace:                           # columns the dropped row filled and the kept one did not
        for c in cols:
            if pd.notna(df.at[t["dropped"], c]) and pd.isna(df.at[t["kept"], c]):
                lost[c] = lost.get(c, 0) + 1
    graph = json.loads((storage / "schema" / "graph.json").read_text(encoding="utf-8"))
    files = {m.table.sources[0] for m in target.members}
    after = [{"name": t["name"], "rows": t["rows"], "origin": t["origin"], "parent": t["parent"], "pk": t["pk"],
              "columns": [c["name"] for c in t["columns"] if c["name"] not in ("_source", "_id")]}
             for t in graph["tables"] if set(t["sample_sources"]) & files or t["parent"] and
             any(t["parent"] == x["name"] and set(x["sample_sources"]) & files for x in graph["tables"])]
    return {"first": first, "merges": mine, "columns": cols, "stacked": stacked, "rows": int(len(df)),
            "dropped": dropped[:6], "dropped_total": len(dropped), "lost": lost, "after": after}


def main() -> None:
    out = Path(sys.argv[1])
    data = {}
    for arg in sys.argv[2:]:
        name, rest = arg.split("=", 1)
        storage, needle = rest.rsplit(":", 1)
        data[name] = case(Path(storage), needle)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(out, {k: (len(v["merges"]), v["rows"], v["dropped_total"]) for k, v in data.items()})


if __name__ == "__main__":
    main()
