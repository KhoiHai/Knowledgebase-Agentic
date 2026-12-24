"""Unit tests of step 7b (context.py, periods.py, describe.py). Run: .venv/bin/python -m pytest tests -q"""
from datetime import date

import pandas as pd

from ssot.ingest.hints import path_hints
from ssot.schema.context import interpret
from ssot.schema.describe import is_description, parse
from ssot.schema.model import Table
from ssot.schema.periods import extract
from ssot.textnorm import words


def _t(name: str, data: dict, kinds: dict, sources: list[str]) -> Table:
    df = pd.DataFrame(data)
    df["_source"] = sources
    return Table(name, df, {**kinds, "_source": "text"}, sources=sorted(set(sources)))


def test_periods_of_sheets_and_titles():
    assert extract("T10", 2025)[0].label == "2025-10"
    assert extract("thang_02_2026")[0].label == "2026-02"
    assert extract("BH_05_26", 2026)[0].label == "2026-05"
    assert extract("BH_05_26")[0] is None                      # '26' alone is not a year
    assert extract("T6 (đến 30-6)", 2026)[0].end == date(2026, 6, 30)
    p, rest = extract("PHAN XÍCH LONG — TUẦN 1 THÁNG 07/2025 (01/07/2025 - 06/07/2025)")
    assert (p.start, p.end, rest) == (date(2025, 7, 1), date(2025, 7, 6), "phan xich long")
    assert extract("Tuần 1", 2025)[0] is None                   # no dates: not a period
    assert extract("CN_Quan1")[0] is None and extract("DonHang")[0] is None


def test_hints_and_words_with_accents():
    assert "month" not in path_hints("x/ChamCong_Q4_2025.xlsx")       # Q4_2025 is a quarter
    assert words("năm") == "nam" and words("PhanXíchLong") == "phan xich long"


def test_sheet_period_checked_against_dates_then_dropped():
    t = _t("hd", {"Ngày": pd.to_datetime(["2025-07-03", "2025-08-09"]), "_sheet": ["Tháng 7", "Tháng 8"]},
           {"Ngày": "date", "_sheet": "text"}, ["BanHang_2025.xlsx"] * 2)
    [t], dec = interpret([t])
    assert "_sheet" not in t.df and dec[0]["action"] == "dropped"
    assert list(t.df["_source"]) == ["BanHang_2025.xlsx#Tháng 7", "BanHang_2025.xlsx#Tháng 8"]
    assert any(c["ok"] and c["detail"] == "2/2 rows" for c in t.checks)


def test_sheet_period_outside_dates_is_kept():
    t = _t("hd", {"Ngày": pd.to_datetime(["2025-07-03", "2025-09-09"]), "_sheet": ["Tháng 7", "Tháng 8"]},
           {"Ngày": "date", "_sheet": "text"}, ["BanHang_2025.xlsx"] * 2)
    [t], dec = interpret([t])
    assert "_sheet" in t.df and dec[0]["action"] == "kept" and not dec[0]["certain"]


def test_sheet_period_without_dates_becomes_a_month_column():
    t = _t("chamcong", {"Mã NV": ["NV1", "NV1"], "_sheet": ["T10", "T11"]}, {"Mã NV": "text", "_sheet": "text"},
           ["ChamCong_Q4_2025.xlsx"] * 2)
    [t], dec = interpret([t])
    assert dec[0]["result"] == "Tháng" and t.kinds["Tháng"] == "date"
    assert list(t.df["Tháng"]) == [pd.Timestamp("2025-10-01"), pd.Timestamp("2025-11-01")]
    assert any(c["ok"] and "period of their file" in c["check"] for c in t.checks)


def test_folder_entities_redundant_linked_or_named():
    sales = _t("don", {"Kho": ["Kho Cần Thơ", "Kho Cần Thơ", "Kho Bình Dương"],
                       "_path_folder": ["Kho_CanTho", "Kho_CanTho", "Kho_BinhDuong"]},
               {"Kho": "text", "_path_folder": "text"}, ["Kho_CanTho/a.csv", "Kho_CanTho/a.csv", "Kho_BinhDuong/b.csv"])
    hd = _t("hd", {"Số HĐ": ["H1", "H2"], "_path_folder": ["CN_Quan1", "CN_GoVap"]},
            {"Số HĐ": "text", "_path_folder": "text"}, ["CN_Quan1/a.csv", "CN_GoVap/b.csv"])
    staff = _t("nhanvien", {"Mã NV": ["N1", "N2"], "Chi nhánh": ["Quận 1", "Gò Vấp"]},
               {"Mã NV": "text", "Chi nhánh": "text"}, ["NhanVien.xlsx"] * 2)
    other = _t("ban", {"Số HĐ": ["H1", "H2"], "_path_folder": ["CN_Q1", "CN_BinhThanh"]},
               {"Số HĐ": "text", "_path_folder": "text"}, ["CN_Q1/a.csv", "CN_BinhThanh/b.csv"])
    tables, dec = interpret([sales, hd, staff, other])
    by = {d["table"]: d for d in dec}
    assert by["don"]["action"] == "dropped" and "_path_folder" not in sales.df          # = Kho
    assert by["hd"]["action"] == "linked" and list(hd.df["Chi nhánh"]) == ["Quận 1", "Gò Vấp"]
    assert by["ban"]["action"] == "named" and not by["ban"]["certain"]                   # no accents known
    assert list(other.df["Chi nhánh"]) == ["Q1", "Binh Thanh"]


def test_unknown_context_is_kept_as_it_is():
    t = _t("x", {"Mã": ["A", "B"], "_path_folder": ["Alpha", "Beta"]}, {"Mã": "text", "_path_folder": "text"},
           ["Alpha/a.csv", "Beta/b.csv"])
    [t], dec = interpret([t])
    assert "_path_folder" in t.df and dec[0]["action"] == "kept" and not dec[0]["certain"]


def test_description_markdown_glossary():
    assert is_description("README.md") and is_description("MoTa_DuLieu.md") and is_description("HuongDan_DuLieu.pdf")
    assert not is_description("BanHang_T07.xlsx")
    g = parse("# Mô tả\n\n| Cột | Ý nghĩa |\n|---|---|\n| ma_kh | Mã khách hàng |\n\n"
              "- trang_thai: chỉ đơn Hoàn thành tính doanh thu\n"
              "| Thư mục | Ghi chú |\n|---|---|\n| 07_NhanSu | Cột nv_ban / nv_xu_ly là mã nhân viên |\n\n"
              "Tồn kho = tổng nhập - tổng bán.\n", "README.md")
    assert g.column("ma_kh") == ["Mã khách hàng"]
    assert g.column("trang_thai") == ["chỉ đơn Hoàn thành tính doanh thu"]
    assert g.column("nv_xu_ly") == ["Cột nv_ban / nv_xu_ly là mã nhân viên"]
    assert g.path(["NhanSu"]) and g.notes == ["Tồn kho = tổng nhập - tổng bán."]
