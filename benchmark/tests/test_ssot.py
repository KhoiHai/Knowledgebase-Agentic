"""Unit tests of the SSOT rules (no file needed). Run: .venv/bin/python -m pytest tests -q"""
from datetime import datetime

from ssot.ingest.hints import path_hints
from ssot.routing import classify
from ssot.tabular.blocks import block_role
from ssot.tabular.clean import clean_table, outline_columns
from ssot.tabular.header import column_names, count_header_rows
from ssot.tabular.model import Grid, RawTable
from ssot.tabular.segment import split_blocks
from ssot.tabular.values import parse_datetime, parse_number, type_column


def test_vietnamese_numbers():
    assert parse_number("20.500") == 20500
    assert parse_number("29,000") == 29000
    assert parse_number("1.300.000 đ") == 1300000
    assert parse_number("1.234,5") == 1234.5
    assert parse_number("0975423319") is None          # leading zero: a code, not a number
    assert parse_number("HD001") is None


def test_mixed_dates():
    assert parse_datetime("01/03/2025") == datetime(2025, 3, 1)
    assert parse_datetime("2025/03/01") == datetime(2025, 3, 1)
    assert parse_datetime("ngày 01 tháng 03 năm 2025") == datetime(2025, 3, 1)
    assert parse_datetime("01/09/2025 21:45") == datetime(2025, 9, 1, 21, 45)


def test_code_columns_stay_text():
    assert type_column("SĐT", ["0975423319", None]).kind == "text"
    assert type_column("Thành tiền", ["123.000", "29,000"]).kind == "int"
    assert type_column("Ngày", ["01/03/2025", "2025/03/02"]).kind == "date"


def test_path_hints():
    assert path_hints("01_BanHang/CN_NguyenTrai/2025/07/bh_01-07-2025.csv")["date"] == "2025-07-01"
    assert path_hints("01_HoaDon/12.2025/Kho_CanTho/x.pdf")["month"] == "2025-12"
    assert path_hints("01_HoaDon/Thang11_2025/Kho_CanTho/x.pdf")["month"] == "2025-11"
    assert path_hints("2025/07/ban_hang.csv")["month"] == "2025-07"
    assert "quarter" not in path_hints("CN_Q1/ban_hang.csv")   # Quận 1, not a quarter


def _doc(heading_count: int, paragraphs: int, tables: list[list[str]]) -> dict:
    """A parsed document: headings, paragraphs and tables (given by their header row)."""
    sections = [{"heading": f"H{i}", "level": 1, "elements": []} for i in range(max(heading_count, 1))]
    if not heading_count:
        sections[0]["heading"] = None
    sections[0]["elements"] = [{"type": "paragraph", "text": "note"}] * paragraphs + \
                              [{"type": "table_ref", "ref": f"T{i}"} for i in range(len(tables))]
    return {"sections": sections,
            "tables": {f"T{i}": {"header": [h], "rows": [["x"] * len(h)]} for i, h in enumerate(tables)}}


def test_document_is_sql_only_when_one_full_table():
    line = ["Mã hàng", "Tên hàng", "SL", "Đơn giá", "Thành tiền"]
    assert classify(_doc(1, 0, [line])).route == "sql"                    # invoice, bảng kê
    assert classify(_doc(1, 1, [line, line])).route == "sql"              # cut by pages + 'Đơn vị: VNĐ'
    assert classify(_doc(1, 3, [line])).route == "doc"                    # fields told in sentences
    assert classify(_doc(1, 0, [["Điều khoản", "Nội dung"]])).route == "doc"   # label | value
    assert classify(_doc(5, 0, [line, ["Kho", "Doanh thu", "Tỷ lệ"]])).route == "doc"  # report
    assert classify(_doc(1, 2, [])).route == "doc"


def test_double_table_and_pivot_are_split():
    cells = [["Mã", "SL", None, "Tổng của SL", "Nhãn Cột"],
             ["A1", 1, None, "Nhãn Hàng", "T1"],
             ["A2", 2, None, "A", 3]]
    blocks = split_blocks(Grid("S", cells))
    assert [b.loc for b in blocks] == ["'S'!A1:B3", "'S'!D1:E3"]
    assert [block_role(b) for b in blocks] == ["data", "pivot"]


def test_two_tier_header():
    rows = [["Ngày", "Đơn hàng", "Đơn hàng", "Chi tiết", "Chi tiết"],
            ["Ngày", "Mã đơn", "Khách hàng", "Tên món", "SL"],
            ["2026-03-01", "CF1", "An", "Trà", 1]]
    n = count_header_rows(rows)
    assert n == 2
    assert column_names(rows[:n], 5) == ["Ngày", "Mã đơn", "Khách hàng", "Tên món", "SL"]


def test_outline_fill_and_totals():
    rows = [["2026-03-01", "CF1", "An", "Trà", 1],
            [None, None, None, "Bánh", 2],
            [None, "CF2", "Bình", "Cà phê", 1],
            ["Cộng ngày 2026-03-01", None, None, None, 4],
            ["THÁNG 04/2026", None, None, None, None],
            ["2026-04-01", "CF3", "Chi", "Trà", 3]]
    t = clean_table(RawTable("t", ["Ngày", "Mã đơn", "Khách", "Món", "SL"], [list(r) for r in rows]))
    assert t.dropped_rows == {"total": 1, "section": 1}
    assert [r[:3] for r in t.rows] == [["2026-03-01", "CF1", "An"], ["2026-03-01", "CF1", "An"],
                                       ["2026-03-01", "CF2", "Bình"], ["2026-04-01", "CF3", "Chi"]]


def test_optional_first_column_is_not_filled_down():
    rows = [["KH1", "DH1", 1], ["KH1", "DH1", 2], [None, "DH2", 1], ["KH2", "DH3", 1]]
    assert outline_columns(rows) == []
