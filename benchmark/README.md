# parsing-test: parser PDF / DOCX / XLSX

Folder experiment. Mục tiêu: parse docx và xlsx ra **cùng schema `document.json`** với PDF (xem `parsing/output.py`),
để sau đó ghép vào `backend/app/parsing`.

```
parsing-test/
  parsing/          bản copy của backend/app/parsing (PDF) + office/ (DOCX, XLSX)
    office/common.py  dựng sections từ block, hoàn thiện bảng (dùng lại tables/headers.py của PDF)
    office/docx.py    đọc thẳng OOXML (zipfile + ElementTree)
    office/xlsx.py    openpyxl
  datatest/{pdf,docx,xlsx}/   file mẫu (sample_* do tools/make_samples.py tạo)
  output/<format>/<tên file>/document.json, .md, .html
  run.py            chạy mọi định dạng
  run_pdf.py        chỉ PDF (giữ như cũ)
  tools/make_samples.py   sinh file docx/xlsx mẫu có các ca khó
```

## Cài và chạy (venv riêng)

```
cd benchmark/parsing-test
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python tools/make_samples.py     # (tuỳ chọn) sinh file mẫu
.venv/Scripts/python run.py                    # mọi file trong datatest/
.venv/Scripts/python run.py docx xlsx          # chỉ các định dạng này
.venv/Scripts/python run.py path/to/file.docx  # file bất kỳ
```
Docling (bảng không kẻ viền cho PDF) không có trong requirements vì rất nặng; dùng venv backend hoặc `pip install docling`.

## API (cùng kiểu với backend)

```python
from parsing import parse_file, parse_pdf, parse_docx, parse_xlsx, detect_format, render_markdown, render_html
d = parse_file(path, docling=client, file_name=name, progress=report)   # nhận dạng theo nội dung file
```
`parse_docx(path, file_name, progress)` / `parse_xlsx(...)` có cùng `file_name`, `progress` như `parse_pdf`
(progress có thể raise để huỷ, như worker đang dùng).

## Khác biệt schema so với PDF (tương thích ngược)

- `document.format`: `pdf | docx | xlsx`
- `source[]`: docx/xlsx có `bbox: null` và thêm `loc`: docx `p12` (đoạn thứ 12), `t3` (bảng thứ 3);
  xlsx `'Doanh thu'!A3:E8` (bảng) / `Sheet1!A1` (ô)
- docx: `page` = trang theo lần render cuối của Word (`lastRenderedPageBreak`), không có thì theo page/section break
- xlsx: mỗi sheet là một "page" `{number, kind: "sheet", name}` và một section (heading = tên sheet)

## DOCX xử lý gì

heading theo outline level / style (Title, Heading N); không có style heading thì dò đoạn ngắn in đậm / chữ lớn và
xếp cấp như PDF (cỡ chữ + kiểu đánh số) · số tự động của Word ("1.", "a)", "Điều 3.") tính từ numbering.xml ·
bảng: gridSpan / vMerge, "repeat header row" = số dòng header, ô gộp dọc được copy xuống ở phần thân, bảng lồng
thành text · bảng 1 cột/ô = khung layout, đọc như đoạn văn · caption "Bảng N" trên/dưới bảng ·
bỏ: mục lục, chữ đã xoá (track changes), field code, header/footer, comment · floats: footnote/endnote, text box.

## XLSX xử lý gì

giá trị như Excel hiển thị (kết quả công thức đã cache, %, số thập phân, ngày); công thức chưa có cache (file sinh
bằng script) giữ `=SUM(...)` · bỏ sheet/dòng/cột ẩn · tách nhiều bảng trong một sheet theo dòng/cột trống ·
dòng tiêu đề trên bảng → caption · dòng "Ghi chú/Nguồn" cuối bảng → đoạn văn · header = các dòng đầu in đậm/tô nền,
không có style thì dòng chữ nằm trên các cột số · merge header → nhãn nhiều tầng ("Doanh thu / Quý 1").

## Chưa hỗ trợ

`.doc`, `.xls` (định dạng nhị phân cũ), `.csv`; ảnh/biểu đồ; hai bảng dính liền không có dòng trống ở giữa
sẽ thành một bảng.

Lưu ý: `parsing/` là bản copy. `models.py` và `output.py` đã sửa (thêm `format`, `loc`, `bbox` có thể null) —
khi ghép vào backend phải copy cả hai file này cùng `office/` và `__init__.py`.
