"""Unit tests of steps 7-10 (schema/). Run: .venv/bin/python -m pytest tests -q"""
import pandas as pd

from ssot.schema.group import _is_period, _version_key
from ssot.schema.model import Table
from ssot.schema.normalize import merge_entities, normalize
from ssot.schema.relations import detect_relations
from ssot.schema.similarity import arithmetic_roles, name_sim


def test_abbreviations_match_names():
    assert name_sim("SL", "Số lượng") == 0.9
    assert name_sim("Số HĐ", "Số hóa đơn") == 0.9
    assert name_sim("ĐVT", "Đơn vị tính") == 0.9
    assert name_sim("ma_kh", "Mã KH") == 1.0
    assert name_sim("SL", "STT") == 0.0


def test_arithmetic_roles_find_qty_price_amount():
    df = pd.DataFrame({"a": [2, 1, 3], "b": [45, 30, 10], "c": [90, 30, 30], "stt": [1, 2, 3]})
    kinds = {c: "int" for c in df}
    assert arithmetic_roles(df, kinds) == {"a": "qty", "b": "price", "c": "amount"}


def test_periods_and_versions_in_paths():
    assert _is_period("2025") and _is_period("07") and _is_period("Q1") and _is_period("Thang11_2025")
    assert not _is_period("CN_Q1") and not _is_period("Kho_CanTho")
    base, rank_final = _version_key("Q1/BanHang_Q1_T03_final.docx")
    base2, rank_v2 = _version_key("Q1/BanHang_Q1_T03_final_v2.docx")
    assert base == base2 and rank_v2 > rank_final


def _lines() -> Table:
    df = pd.DataFrame({
        "Mã đơn": ["D1", "D1", "D2", "D3", "D3"],
        "Mã KH": ["K1", "K1", "K2", "K1", "K1"],
        "Khách": ["An", "An", "Bình", "An", "An"],
        "Mã hàng": ["H1", "H2", "H1", "H2", "H3"],
        "Tên hàng": ["Trà", "Bánh", "Trà", "Bánh", "Kẹo"],
        "SL": [1, 2, 1, 1, 4],
    })
    return Table("ban_hang", df, {"Mã đơn": "text", "Mã KH": "text", "Khách": "text", "Mã hàng": "text",
                                  "Tên hàng": "text", "SL": "int"})


def test_split_lines_into_orders_customers_products():
    tables = {t.name: t for t in normalize([_lines()])}
    assert list(tables["ban_hang"].df.columns) == ["Mã đơn", "Mã hàng", "SL"]
    assert tables["ban_hang"].pk == ["Mã đơn", "Mã hàng"]
    assert list(tables["don"].df.columns) == ["Mã đơn", "Mã KH"]
    assert list(tables["kh"].df.columns) == ["Mã KH", "Khách"]
    assert list(tables["hang"].df.columns) == ["Mã hàng", "Tên hàng"]
    assert all(c["ok"] for t in tables.values() for c in t.checks)        # lossless
    edges = {(e.table, e.column, e.ref_table) for e in detect_relations(list(tables.values()))}
    assert edges == {("ban_hang", "Mã đơn", "don"), ("ban_hang", "Mã hàng", "hang"), ("don", "Mã KH", "kh")}


def test_partial_keys_are_not_merged():
    catalog = Table("danhmuc", pd.DataFrame({"Mã cũ": ["A1", "A2"], "Tên": ["x", "y"]}),
                    {"Mã cũ": "text", "Tên": "text"}, pk=["Mã cũ"])
    seen = Table("sp", pd.DataFrame({"ma_sp": ["A1", "A2", "B1", "B2"], "ten": ["x", "y", "x", "y"]}),
                 {"ma_sp": "text", "ten": "text"}, origin="split", pk=["ma_sp"])
    assert len(merge_entities([catalog, seen])) == 2            # new codes are not catalog rows
    seen.df = seen.df.iloc[:2]
    assert len(merge_entities([catalog, seen])) == 1
