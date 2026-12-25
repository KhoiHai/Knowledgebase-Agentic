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


def test_surrogate_key_is_declared_in_the_graph(tmp_path):
    """A table without a natural key gets _id: graph.json must list that column, since the
    destination writers create tables from it (SQLite: PRIMARY KEY ("_id") on a missing column
    is read as a string literal -> 'expressions prohibited in PRIMARY KEY')."""
    from ssot.schema.graph import schema_graph
    from ssot.schema.materialize import materialize
    df = pd.DataFrame({"Ca": ["Sáng", "Sáng"], "SL": [1.5, 1.5]})          # duplicated rows: no key
    t = Table("records", df, {"Ca": "text", "SL": "float"})
    acc = {"rows_in": 2, "rows_out": 2, "deduplicated": 0, "superseded": 0}
    g = materialize([t], [], schema_graph("b", [t], [], acc), tmp_path)
    node = g["tables"][0]
    assert node["pk"] == ["_id"] and node["columns"][0]["name"] == "_id"


def test_table_names_single_sheet_takes_file_name_and_period_is_dropped(tmp_path):
    import openpyxl
    from ssot.schema.group import without_period
    from ssot.tabular import from_workbook
    one, two = openpyxl.Workbook(), openpyxl.Workbook()
    one.active.title = "Records"
    two.active.title = "DonHang"
    two.create_sheet("KhachHang")
    for ws, header in [(one.active, ["Mã", "Tên", "SL"]), (two.worksheets[0], ["Mã đơn", "Ngày", "Tổng"]),
                       (two.worksheets[1], ["Mã KH", "Họ tên", "SĐT"])]:
        ws.append(header)                     # different columns: two tables, not one split in two
        for i in range(3):
            ws.append([f"M{i}", f"Tên {i}", i + 1])
    one.save(tmp_path / "staff.xlsx")
    two.save(tmp_path / "QuanLy.xlsx")
    assert [t.name for t in from_workbook(tmp_path / "staff.xlsx", "staff").tables] == ["staff"]
    assert sorted(t.name for t in from_workbook(tmp_path / "QuanLy.xlsx", "QuanLy").tables) == ["DonHang", "KhachHang"]
    assert without_period("sobanhang_caphemoc_t3_t5_2026") == "sobanhang_caphemoc"
    assert without_period("ban_hang") == "ban_hang" and without_period("2025") == "2025"


def _src(name, df, path=None):
    kinds = {c: "int" if pd.api.types.is_integer_dtype(df[c]) else "text" for c in df.columns}
    return Table(name, df, kinds, sources=[path or f"{name}.csv"]), {"path": path or f"{name}.csv"}


def test_merge_needs_fit_on_both_tables():
    """calendar (Date, Factory, Working) shares 2 of 3 columns with a shift log of 6: not merged."""
    from ssot.schema.group import consolidate
    days = pd.date_range("2025-01-01", periods=40).strftime("%Y-%m-%d")
    log = pd.DataFrame({"Date": days, "Factory": ["F1", "F2"] * 20, "Batch": [f"B{i:04d}" for i in range(40)],
                        "Plan": range(40), "Good": range(40), "Workers": range(40)})
    cal = pd.DataFrame({"Date": days, "Factory": ["F1", "F2"] * 20, "Working": [1] * 40})
    tables, _ = consolidate([_src("shift_log", log), _src("calendar", cal)])
    assert sorted(t.name for t in tables) == ["calendar", "shift_log"]
    assert {t.name: t.rows for t in tables} == {"calendar": 40, "shift_log": 40}


def test_same_codes_with_other_numbers_are_not_merged():
    """Quotes and shipments of the same orders and SKUs, with other quantities: two tables."""
    from ssot.schema.group import consolidate
    orders = [f"SO25-{i:03d}" for i in range(20)]
    skus = [f"P{i % 5:02d}" for i in range(20)]
    ship = pd.DataFrame({"Order": orders, "SKU": skus, "Qty": [1000 + i for i in range(20)],
                         "USD unit": [100 + i for i in range(20)]})
    quote = pd.DataFrame({"Order": orders, "SKU": skus, "Qty": [1500 + i for i in range(20)],
                          "USD/unit": [100 + i for i in range(20)]})        # another header: a fuzzy merge
    tables, _ = consolidate([_src("shipment", ship), _src("quote", quote)])
    assert sorted(t.name for t in tables) == ["quote", "shipment"]
    same = quote.assign(Qty=ship["Qty"])                          # same numbers: one table
    tables, _ = consolidate([_src("shipment", ship), _src("quote", same)])
    assert len(tables) == 1


def test_tables_of_their_own_files_are_related_not_merged():
    """A repair log keyed by batch is not columns of the shift log: two tables and a foreign key."""
    batches = [f"B{i:04d}" for i in range(30)]
    shifts = Table("shift_log", pd.DataFrame({"Batch": batches, "Good": range(30)}),
                   {"Batch": "text", "Good": "int"}, origin="union")
    repairs = Table("repair_log", pd.DataFrame({"Batch": batches[:12], "Minutes": [30] * 12,
                                                "Reason": ["Tool"] * 12}),
                    {"Batch": "text", "Minutes": "int", "Reason": "text"}, origin="file")
    tables = normalize([shifts, repairs])
    assert sorted(t.name for t in tables) == ["repair_log", "shift_log"]
    edges = [(e.table, e.column, e.ref_table) for e in detect_relations(tables) if e.confirmed]
    assert ("repair_log", "Batch", "shift_log") in edges
    assert ("shift_log", "Batch", "repair_log") not in edges
