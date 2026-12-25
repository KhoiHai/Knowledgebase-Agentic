"""Build the schema report page (steps 7-10) from storage/business_*/schema/graph.json.

    .venv/bin/python tools/build_schema_report.py            -> storage/schema_report.html

The page shows, per business, the tables and the foreign keys found between them with their match
rate, the checks, the context decisions (step 7b), a profile of the values of every column with a
few sample rows, and benchmark questions answered by SQL on the loaded DuckDB warehouses.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
STORAGE = ROOT / "storage"
TEMPLATE = Path(__file__).with_name("schema_report.html")
OUT = STORAGE / "schema_report.html"
NOTE_MAX = 320
TOP = 6                       # most frequent values shown per text column
BINS = 14                     # histogram bars per numeric column
SAMPLE_ROWS = 8
CELL_MAX = 60

# Questions of datatest/*/questions.jsonl answered with SQL on the warehouse (joins across the
# normalized tables); the expected answer is the one of answers.jsonl.
SPOT_CHECKS = [
    ("business_18", "b18_q02", "Có bao nhiêu mặt hàng được bán ra trong tháng 12 năm 2025?", "18",
     """SELECT count(DISTINCT h."Mã hàng") FROM hoa_don h JOIN don d USING ("Đơn số")
        WHERE d."Ngày" >= DATE '2025-12-01' AND d."Ngày" < DATE '2026-01-01'"""),
    ("business_18", "b18_q03", "Khách Hoàng Hữu Hải mua hàng lần đầu vào ngày nào?", "2025-10-08",
     """SELECT min(d."Ngày") FROM don d JOIN khachhang_daily k USING ("Mã đại lý") WHERE k."Tên đại lý" = 'Hoàng Hữu Hải'"""),
    ("business_18", "b18_q04", "Kho Cần Thơ chiếm bao nhiêu phần trăm doanh thu toàn hệ thống tháng 10 năm 2025?", "15.87",
     """SELECT round(100 * sum(CASE WHEN d."Kho" = 'Kho Cần Thơ' THEN h."Thành tiền" END) / sum(h."Thành tiền"), 2)
        FROM hoa_don h JOIN don d USING ("Đơn số") WHERE strftime(d."Ngày", '%Y-%m') = '2025-10'"""),
    ("business_16", "b16_q01", "Đơn DH260330-0577 là của khách nào?", "Võ Thu Hoa",
     """SELECT k.ten_kh FROM don_hang d JOIN khach_hang k USING (ma_kh) WHERE d.ma_don = 'DH260330-0577'"""),
    ("business_16", "b16_q03", "Ngày 04/04/2026 cửa hàng bán được bao nhiêu tiền?", "5340000",
     """SELECT sum(c.thanh_tien) FROM chi_tiet_don_hang c JOIN don_hang d USING (ma_don)
        WHERE d.ngay_dat = DATE '2026-04-04'"""),
    ("business_16", "b16_q04", "cho hoi the nho 64GB thuoc nhom hang nao", "Lưu trữ",
     """SELECT loai FROM san_pham WHERE lower(ten_sp) LIKE '%thẻ nhớ 64gb%'"""),
    ("business_17", "b17_q01", "Khách trả lại mặt hàng nào nhiều nhất?", "Hạt cho chó Pedigree 1.5kg",
     """SELECT s.ten_sp FROM phieu_tra_hang r JOIN sp s USING (ma_sp) GROUP BY 1 ORDER BY sum(r.so_luong) DESC LIMIT 1"""),
    ("business_17", "b17_q02", "Bao nhiêu phiếu trả hàng được lập trong tháng 10?", "6",
     """SELECT count(*) FROM phieu_tra WHERE strftime(ngay_tra, '%m') = '10'"""),
]


def _cell(v) -> str | None:
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat() if v == v.normalize() else v.isoformat(sep=" ", timespec="minutes")
    if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
        text = f"{int(v):,}" if float(v).is_integer() else f"{float(v):,.2f}".rstrip("0")
        return text.replace(",", " ").replace(".", ",").replace(" ", ".")      # 1.850.000 ; 15,87
    s = str(v)
    return s if len(s) <= CELL_MAX else s[:CELL_MAX - 1] + "…"


def _profile(s: pd.Series, kind: str) -> dict:
    """What the values of one column look like: filled share, distinct count, and per type the most
    frequent values, a histogram or the rows per month."""
    v = s.dropna()
    out = {"filled": round(len(v) / len(s), 4) if len(s) else 0, "distinct": int(v.nunique())}
    if v.empty:
        return out
    if kind in ("int", "float"):
        x = v.astype(float)
        out.update(min=_cell(x.min()), med=_cell(float(x.median())), max=_cell(x.max()))
        if x.nunique() > 1:
            out["hist"] = [int(c) for c in pd.cut(x, BINS).value_counts(sort=False)]
            out["lo"], out["hi"] = float(x.min()), float(x.max())
    elif kind in ("date", "datetime"):
        d = pd.to_datetime(v)
        out.update(min=_cell(d.min().normalize()), max=_cell(d.max().normalize()))
        months = d.dt.strftime("%Y-%m").value_counts().sort_index()
        if len(months) > 24:
            months = d.dt.strftime("%Y").value_counts().sort_index()
        out["months"] = [[k, int(n)] for k, n in months.items()]
    else:
        vc = v.astype(str).value_counts()
        if out["distinct"] == len(v):
            out["unique"] = True
            out["examples"] = [_cell(x) for x in v.astype(str).iloc[[0, len(v) // 2, -1]].unique()]
        else:
            out["top"] = [[_cell(k), int(n)] for k, n in vc.head(TOP).items()]
            out["other"] = int(vc.iloc[TOP:].sum())
    return out


def _data(business: str, t: dict) -> dict:
    """Column profiles and sample rows of a materialized table (storage/<b>/schema/tables/<t>.parquet)."""
    df = pd.read_parquet(STORAGE / business / "schema" / "tables" / f"{t['name']}.parquet")
    df = df[[c for c in df.columns if c not in ("_id", "_source")]]
    kinds = {c["name"]: c["type"] for c in t["columns"]}
    for c in df.columns:
        if kinds.get(c) == "date":
            df[c] = pd.to_datetime(df[c])
    step = max(len(df) // SAMPLE_ROWS, 1)
    sample = df.iloc[::step].head(SAMPLE_ROWS)
    return {"prof": {c: _profile(df[c], kinds.get(c, "text")) for c in df.columns},
            "sample": [[_cell(v) for v in row] for row in sample.itertuples(index=False)],
            "scols": list(df.columns)}


def _business(g: dict) -> dict:
    return {
        "id": g["business"],
        "summary": g["summary"],
        "tables": [{
            "name": t["name"], "rows": t["rows"], "pk": t["pk"], "surrogate": t["surrogate_key"],
            "origin": t["origin"], "parent": t["parent"], "files": t["files"],
            "notes": [n if len(n) <= NOTE_MAX else n[:NOTE_MAX] + "…" for n in t["notes"]
                      if not n.startswith("context '")],
            "cols": [[c["name"], c["type"], ("p" if c.get("pk") else "") + ("f" if c.get("fk") else "")]
                     for c in t["columns"]],
            "desc": t.get("desc"), "cdesc": {c["name"]: c["desc"] for c in t["columns"] if c.get("desc")},
            **_data(g["business"], t),
        } for t in g["tables"]],
        "ctx": [{"t": d["table"], "c": d["column"], "k": d["kind"], "a": d["action"], "r": d["result"],
                 "why": d["reason"], "v": d["values"], "sure": d["certain"]} for d in g.get("context", [])],
        "glossary": g.get("glossary"),
        "rels": [{"t": r["table"], "c": r["column"], "rt": r["ref_table"], "rc": r["ref_column"],
                  "vm": r["value_match"], "rm": r["row_match"], "n": r["rows"], "orph": r["orphans"],
                  "ok": r["confirmed"], "en": r.get("enforced", False)} for r in g["relations"]],
        "checks": [{"t": c["table"], "c": c["check"], "ok": c["ok"], "d": c.get("detail", "")} for c in g["checks"]],
    }


def _spot_checks() -> list[dict]:
    out = []
    for business, qid, question, expected, sql in SPOT_CHECKS:
        db = duckdb.connect(str(STORAGE / business / "schema" / "warehouse.duckdb"), read_only=True)
        try:
            got = db.execute(sql).fetchall()[0][0]
        finally:
            db.close()
        got = str(got)
        out.append({"b": business, "id": qid, "q": question, "want": expected, "got": got,
                    "ok": got == expected, "sql": " ".join(sql.split())})
    return out


def main() -> None:
    graphs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(STORAGE.glob("business_*/schema/graph.json"))]
    if not graphs:
        sys.exit("no storage/business_*/schema/graph.json: run `python -m ssot --all` first")
    data = {"businesses": [_business(g) for g in graphs], "spot": _spot_checks()}
    rels = [r for b in data["businesses"] for r in b["rels"]]
    rows = sum(r["n"] for r in rels)
    matched = sum(r["rm"] * r["n"] for r in rels)
    checks = [c for b in data["businesses"] for c in b["checks"]]
    ctx = [d for b in data["businesses"] for d in b["ctx"]]
    period = [g["summary"]["context"] for g in graphs]
    figures = {
        "CTX": f"{sum(d['sure'] for d in ctx)}/{len(ctx)}",
        "PERIOD": f"{sum(p['period_inside'] for p in period):,}/{sum(p['period_rows'] for p in period):,}".replace(",", "."),
        "TABLES": sum(len(b["tables"]) for b in data["businesses"]),
        "RELS": len(rels),
        "EXACT": sum(r["ok"] for r in rels),
        "MATCH": f"{100 * matched / rows:.2f}".replace(".", ","),
        "CHECKS": f"{sum(c['ok'] for c in checks)}/{len(checks)}",
        "SPOT": f"{sum(s['ok'] for s in data['spot'])}/{len(data['spot'])}",
        "ROWS": f"{sum(b['summary']['rows_in'] for b in data['businesses']):,}".replace(",", "."),
    }
    html = TEMPLATE.read_text(encoding="utf-8")
    for k, v in figures.items():
        html = html.replace("{{" + k + "}}", str(v))
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = html.replace("{{DATA}}", payload)
    OUT.write_text(html, encoding="utf-8")
    print(f"{OUT} ({OUT.stat().st_size / 1024:.0f} KB): {figures}")


if __name__ == "__main__":
    main()
