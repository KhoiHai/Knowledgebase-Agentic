"""Generate synthetic DOCX / XLSX samples covering the hard cases (datatest/docx/sample_*.docx, datatest/xlsx/sample_*.xlsx).

    python tools/make_samples.py
Real files go next to them; these only make sure every branch of the parsers runs.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import openpyxl
from docx import Document
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from openpyxl.styles import Font, PatternFill

ROOT = Path(__file__).resolve().parents[1] / "datatest"


def _repeat_header(row) -> None:
    trpr = row._tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader")
    el.set(qn("w:val"), "true")
    trpr.append(el)


def docx_styled(path: Path) -> None:
    d = Document()
    d.add_paragraph("Báo cáo kết quả kinh doanh 2025", style="Title")
    d.add_heading("Tổng quan", level=1)
    d.add_paragraph("Năm 2025 doanh thu tăng trưởng mạnh ở cả ba miền. Báo cáo này trình bày số liệu chi tiết "
                    "theo khu vực và theo quý.")
    d.add_paragraph("Doanh thu thuần đạt kế hoạch", style="List Number")
    d.add_paragraph("Chi phí vận hành giảm", style="List Number")
    d.add_paragraph("Mở rộng thêm 12 chi nhánh", style="List Bullet")
    d.add_heading("Số liệu theo khu vực", level=1)
    d.add_heading("Doanh thu theo quý", level=2)
    d.add_paragraph("Bảng 1: Doanh thu theo khu vực và quý (tỷ đồng)")
    t = d.add_table(rows=6, cols=4)
    t.style = "Table Grid"
    t.cell(0, 0).merge(t.cell(1, 0)).text = "Khu vực"
    t.cell(0, 1).merge(t.cell(0, 3)).text = "Năm 2025"
    for j, q in enumerate(["Quý 1", "Quý 2", "Quý 3"], 1):
        t.cell(1, j).text = q
    data = [("Miền Bắc", "120,5", "130,2", "128"), ("Miền Bắc", "15", "16", "17"),
            ("Miền Trung", "80", "85,5", "90"), ("Miền Nam", "200", "210", "215,7")]
    for i, row in enumerate(data, 2):
        for j, v in enumerate(row):
            t.cell(i, j).text = v
    t.cell(2, 0).merge(t.cell(3, 0)).text = "Miền Bắc"        # vertical merge in the body
    _repeat_header(t.rows[0])
    _repeat_header(t.rows[1])
    d.add_paragraph("Miền Nam tiếp tục dẫn đầu về doanh thu.")
    d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    d.add_heading("Kết luận", level=1)
    d.add_paragraph("Kế hoạch 2026 tập trung vào miền Trung.")
    d.save(path)


def docx_unstyled(path: Path) -> None:
    """Typical Vietnamese admin document: no heading styles, bold numbered titles, a layout table on top."""
    d = Document()
    box = d.add_table(rows=1, cols=1)                        # layout box: read as text
    box.cell(0, 0).text = "CÔNG TY TNHH ABC"
    box.cell(0, 0).add_paragraph("Số: 12/2025/QĐ-ABC")

    def bold(text: str, size: float | None = None):
        p = d.add_paragraph()
        r = p.add_run(text)
        r.bold = True
        if size:
            r.font.size = Pt(size)
        return p

    bold("QUY ĐỊNH VỀ CÔNG TÁC PHÍ", 14)
    bold("I. QUY ĐỊNH CHUNG")
    bold("1. Phạm vi áp dụng")
    d.add_paragraph("Quy định này áp dụng cho toàn bộ nhân viên chính thức và thử việc của công ty khi được cử đi "
                    "công tác trong nước.")
    bold("2. Định mức")
    d.add_paragraph("Định mức chi tiêu được quy định trong bảng dưới đây.")
    t = d.add_table(rows=4, cols=3)
    t.style = "Table Grid"
    for j, h in enumerate(["Chức danh", "Lưu trú (đồng/đêm)", "Phụ cấp (đồng/ngày)"]):
        t.cell(0, j).paragraphs[0].add_run(h).bold = True
    for i, row in enumerate([("Giám đốc", "1.500.000", "300.000"), ("Trưởng phòng", "1.000.000", "250.000"),
                             ("Nhân viên", "700.000", "200.000")], 1):
        for j, v in enumerate(row):
            t.cell(i, j).text = v
    d.add_paragraph("Bảng 2: Định mức công tác phí")
    bold("II. THỦ TỤC THANH TOÁN")
    d.add_paragraph("a) Giấy đề nghị thanh toán có chữ ký của trưởng bộ phận;")
    d.add_paragraph("b) Hoá đơn hợp lệ.")
    kv = d.add_table(rows=2, cols=2)                         # label | value, no header
    kv.cell(0, 0).text, kv.cell(0, 1).text = "Người lập", "Nguyễn Văn A"
    kv.cell(1, 0).text, kv.cell(1, 1).text = "Ngày", "01/12/2025"
    d.save(path)


def xlsx_report(path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Doanh thu"
    bold, fill = Font(bold=True), PatternFill("solid", fgColor="FFDDEBF7")
    ws["A1"] = "BÁO CÁO DOANH THU 2025"
    ws.merge_cells("A1:E1")
    ws["A1"].font = Font(bold=True, size=14)
    ws["A3"], ws["B3"], ws["C3"] = "Khu vực", "Sản phẩm", "Doanh thu"
    ws.merge_cells("A3:A4")
    ws.merge_cells("B3:B4")
    ws.merge_cells("C3:E3")
    ws["C4"], ws["D4"], ws["E4"] = "Quý 1", "Quý 2", "Tỷ trọng"
    for row in ws["A3:E4"]:
        for c in row:
            c.font, c.fill = bold, fill
    rows = [("Miền Bắc", "Laptop", 120.5, 130.25, 0.315), (None, "Điện thoại", 80, 90, 0.2),
            ("Miền Nam", "Laptop", 200, 210, 0.485)]
    for i, r in enumerate(rows, 5):
        for j, v in enumerate(r, 1):
            ws.cell(i, j, v)
        ws.cell(i, 5).number_format = "0.0%"
        ws.cell(i, 4).number_format = "#,##0.00"
    ws.merge_cells("A5:A6")
    ws["A8"], ws["C8"], ws["D8"] = "Tổng", "=SUM(C5:C7)", "=SUM(D5:D7)"     # no cached value
    ws["A8"].font = bold
    ws["A9"] = "Ghi chú: số liệu chưa kiểm toán."
    ws.column_dimensions["G"].hidden = True
    ws["G5"] = "cột ẩn, không được đọc"

    ws2 = wb.create_sheet("Nhân sự")
    ws2["A1"] = "Danh sách nhân sự"
    ws2.append([])
    ws2.append(["Mã NV", "Họ tên", "Ngày vào làm", "Lương"])
    for c in ws2[3]:
        c.font = bold
    ws2.append(["NV001", "Nguyễn Văn A", dt.date(2023, 5, 1), 15000000])
    ws2.append(["NV002", "Trần Thị B", dt.datetime(2024, 1, 15, 8, 30), 18500000])
    ws2.append([])
    ws2.append(["Phòng ban", "Số người"])
    ws2.append(["Kỹ thuật", 12])
    ws2.append(["Kinh doanh", 8])
    ws2["F1"] = ("Sheet này có hai bảng tách bởi dòng trống, và một đoạn ghi chú dài đặt riêng bên phải để kiểm "
                 "tra việc nhận diện đoạn văn trong Excel.")

    hidden = wb.create_sheet("Tham số")
    hidden["A1"] = "sheet ẩn"
    hidden.sheet_state = "hidden"
    wb.save(path)


def main() -> None:
    (ROOT / "docx").mkdir(parents=True, exist_ok=True)
    (ROOT / "xlsx").mkdir(parents=True, exist_ok=True)
    docx_styled(ROOT / "docx" / "sample_styled.docx")
    docx_unstyled(ROOT / "docx" / "sample_unstyled.docx")
    xlsx_report(ROOT / "xlsx" / "sample_report.xlsx")
    print("samples written to", ROOT)


if __name__ == "__main__":
    main()
