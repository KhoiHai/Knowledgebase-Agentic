# ssot — Initial Single-Source-of-Truth Parsing (bước 1–10)

Biến một folder file thô của khách hàng thành:
- **SQL-related** → bảng sạch dạng **parquet** (từ xlsx, csv, và pdf/docx khi file là một bảng đầy đủ)
- **SQL-free** → **document.json** (cấu trúc) + **document.md** (nội dung, giữ nguyên bảng) cho vector DB

rồi từ các bảng SQL-related dựng **schema quan hệ** (bước 7–10): gom bảng, khoá chính, chuẩn hoá,
khoá ngoại, đồ thị schema, DDL và nạp vào **DuckDB**.

## Chạy

```bash
cd benchmark
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m ssot datatest/business_18/data        # -> storage/business_18/
.venv/bin/python -m ssot datatest/business_18/data -o out  # chọn thư mục lưu
.venv/bin/python -m ssot --all -q                          # mọi datatest/business_*/data (bước 1–10)
.venv/bin/python -m ssot --all -q --no-schema              # chỉ bước 1–6
.venv/bin/python -m ssot.schema storage/business_18        # chỉ bước 7–10 trên storage có sẵn
.venv/bin/python -m pytest tests -q                        # test các luật
```

## Kết quả (storage local)

```
storage/<business>/
  inventory.json                   mọi file: path, format, sha256, path hints, route + lý do, output, lỗi
  raw/<sha[:2]>/<sha256>.<ext>     bản gốc, lưu theo hash (file trùng chỉ lưu 1 lần)
  sql/<đường dẫn file>/            <bảng>.parquet + manifest.json
  docs/<đường dẫn file>/           document.json + document.md
  schema/                          bước 7–10
    tables/<bảng>.parquet          bảng đã gom + chuẩn hoá
    schema.sql                     DDL (PRIMARY KEY, UNIQUE, FOREIGN KEY)
    warehouse.duckdb               database đã nạp, khoá được DB kiểm tra
    graph.json                     schema graph: bảng, cột, PK, FK + tỉ lệ khớp, ghi chú, các check
    catalog.json                   đăng ký bảng → parquet, số dòng, PK, FK
```

`manifest.json` ghi cho từng bảng: số dòng, cột (kiểu, vai trò `context | data | provenance`,
header nhiều tầng), vùng nguồn (`'Sheet'!A3:K430`, `T1 (pages 1-23)`), số dòng bị bỏ theo lý do;
và các vùng bị bỏ (pivot, summary, sheet ẩn, bảng nhãn/giá trị) kèm lý do.

## Pipeline

| Bước | Module | Làm gì |
|---|---|---|
| 1–2 Ingest, Listing | `ingest/inventory.py`, `ingest/hints.py` | duyệt cây, nhận format theo nội dung, sha256, đánh dấu file trùng; tên folder/file → hint (ngày, tháng, quý, năm) |
| 3 Uploading | `ingest/storage.py` | copy bản gốc vào `raw/` theo hash |
| 4 Inventory | `ingest/storage.py` | `inventory.json` → router |
| 5 Routing | `pipeline.py`, `routing/classifier.py` | xlsx/csv → SQL (giả định); pdf/docx → parse rồi kiểm tra **có phải một bảng đầy đủ**; txt → doc |
| 5 Parsing (SQL) | `tabular/` | xem dưới |
| 5 Parsing (doc) | `document/` + `parsing/` | cấu trúc section/bảng/đoạn |
| 6 Saving | `tabular/writer.py`, `document/` | parquet + manifest / json + md |

### Phân loại pdf/docx (`routing/classifier.py`)

**Giả định hiện tại:** pdf/docx chỉ là SQL-related khi **cả file là một bảng đầy đủ**. Luật thuần cấu
trúc, không dùng keyword:
- tối đa 1 heading (tiêu đề) — `DOC_MAX_HEADINGS`
- có ≥ 1 bảng, mọi bảng **cùng một header** (bảng bị cắt qua trang vẫn là một bảng)
- mọi bảng ≥ 3 cột (bảng 2 cột "Điều khoản | Nội dung" là bảng nhãn/giá trị) — `DOC_MIN_TABLE_COLUMNS`
- tối đa 1 đoạn văn ngoài bảng (vd. "Đơn vị tính: VNĐ") — `DOC_MAX_PARAGRAPHS`

Sai một điều → SQL-free; lý do ghi ở `inventory.json → route_reason`. Báo cáo, sổ tay, hợp đồng,
hướng dẫn… → doc. **Chưa xử lý** case "SQL đội lốt document" (chứng từ có field nằm ngoài bảng:
form `Số hóa đơn: …`, câu văn "Đơn số … ngày … xuất từ kho …", dòng nhóm của bảng kê) — để sau.

#### Datatest đã được chỉnh theo giả định này

334 chứng từ ở b18/b19/b20 vốn để field ngoài bảng được viết lại thành **một bảng phẳng**, field
thành cột (`tools/flatten_documents.py`; trước khi ghi, tool kiểm tra tổng các dòng = tổng in trên
chứng từ):

| Business | File | Dạng cũ | Cột thêm vào bảng |
|---|---|---|---|
| b18 `01_HoaDon/2025-10` | 140 hoá đơn | form | Số hóa đơn, Ngày, Kho xuất, NV kinh doanh, Mã khách hàng, Khách hàng |
| b18 `01_HoaDon/Thang11_2025` | 146 phiếu xuất | câu văn | Đơn số, Ngày, Kho, Nhân viên, Mã đại lý, Đại lý |
| b18 `01_HoaDon/12.2025` | 3 bảng kê | bảng/hoá đơn + dòng nhóm | Hóa đơn, Ngày, Kho, NV, Mã khách hàng, Khách hàng |
| b19 `02_KhoHang/NhapHang`, b20 `02_ChungTu/NhapHang` | 45 phiếu nhập | form | Số phiếu, Ngày nhập, Nhà cung cấp |

Bản gốc giữ ở `datatest_original/business_18..20`.

### Nhánh SQL-related (`tabular/`)

```
xlsx/csv: readers → segment → blocks → clean → consolidate → writer
pdf/docx: parsing/ → documents → clean → consolidate → writer
```

- `readers.py`: giá trị Excel đã tính, bỏ sheet ẩn, **fill ô merge** bằng giá trị góc trên-trái;
  CSV tự dò encoding và dấu phân cách.
- `segment.py`: cắt sheet theo dòng/cột trống (XY-cut) → tách **bảng đôi** (bảng chính A:L + pivot
  O:V), tiêu đề phía trên, bảng tổng hợp phía dưới.
- `blocks.py`: vai trò từng block — `title` (thành caption), `note`, `pivot` (bỏ: "Tổng của…",
  "Nhãn Hàng", "Row Labels", "Grand Total"…), `data`.
- `header.py`: header nhiều tầng (dòng 2 chỉ được nhận khi dòng trên là nhãn nhóm merge), tên cột
  = nhãn tầng thấp nhất.
- `clean.py`: bỏ dòng trống, header lặp lại (qua trang), dòng section ("THÁNG 03/2026"), dòng
  tổng ("Cộng ngày…", "Tổng cộng", "Cộng tiền hàng"); **fill-down cột outline** (sổ ghi ngày/mã
  đơn/khách chỉ ở dòng đầu mỗi nhóm).
- `consolidate.py`: bỏ bảng **summary** nhỏ cạnh bảng chi tiết (sheet "Tổng hợp"); **gộp các bảng
  cùng schema trong một file** (sheet theo tháng/tuần, mỗi hoá đơn một bảng trong bảng kê), giữ
  `_sheet`, `_title` để không mất thông tin phân biệt.
- `documents.py`: mỗi bảng của document (parser đã nối bảng qua trang) → một bảng; tiêu đề thành
  caption, dòng ghi chú thành note.
- `values.py`: ép kiểu theo cột — số kiểu VN (`20.500`, `29,000`, `1.300.000 đ`), ngày lẫn định dạng
  (`01/03/2025`, `2025/03/01`, `ngày 01 tháng 03 năm 2025`); cột mã (Mã…, SĐT, Số HĐ) luôn là text
  để giữ số 0 đầu. Cột chỉ đổi kiểu khi ≥ 95% giá trị parse được; phần còn lại ghi vào manifest.

Cột provenance: `_sheet`, `_row` (dòng gốc trong Excel/CSV) để truy vết và để bước sau tách dòng lỗi.

## Bước 7–10: Relation Schema Building (`schema/`)

```
storage/<b>/sql  →  load → group (7a) → context (7b) → normalize: split · keys · merge (8a) → relations (8a)
                 →  refine: tách trùng hợp · tên · mô tả (8b, tuỳ chọn --llm) →  graph (9a) → materialize: DDL · DuckDB · catalog (10a)
```

| Bước sơ đồ | Module | Làm gì |
|---|---|---|
| 7a Grouping | `similarity.py`, `group.py` | So cột theo **tên** (kể cả viết tắt: `SL`~`Số lượng`, `Số HĐ`~`Số hóa đơn`), **giá trị** (trùng giá trị, cùng dạng mã `XF00002`~`XF00007`) và **vai trò số học** (cột nào thoả SL × giá = tiền). Hai bảng là một khi ≥ 60% cột của **cả hai bảng** khớp (lịch làm việc 3 cột khớp 2 cột của sổ ca 16 cột → bảng khác), **mã bản ghi** khớp theo giá trị, cùng vai trò (lặp theo dòng hay duy nhất), và các dòng **cùng mã** ở hai bảng phải **cùng số liệu** (≥ 50%: báo giá và phiếu xuất cùng đơn, cùng SKU nhưng khác SL → hai bảng). Bảng không có cột mã: phải khớp hết cột. |
| 7a Path Guidance | `group.py` | Ngày cho file không có ngày (`bh_01-07-2025.csv`), `_path_month` + cột ngày-trong-tháng → `_path_date`, `_path_folder` (chi nhánh/kho khác nhau giữa các file; folder kỳ như `2025`, `Q1` bị bỏ qua) |
| 7a Union Dedup | `group.py` | Chỉ giữ **phiên bản mới nhất** (`_final` < `_final_v2`); bỏ dòng lặp ở bảng **khác cấu trúc** (sheet tổng hợp chép lại phiếu nhập), chỉ khi dòng đó không có thêm cột nào mà dòng giữ lại thiếu. File cùng cấu trúc không so (b15: mỗi chi nhánh đánh số HĐ lại từ HD00001). Cột `_source` giữ file gốc của từng dòng. Cột số lệch ×1000 giữa các file được ghi chú (b20 Gò Vấp: nghìn đồng). |
| 7b Context Interpretation | `context.py`, `periods.py`, `describe.py` | Diễn giải `_sheet`, `_title`, `_path_*`, **chỉ khi chắc chắn**, mơ hồ thì giữ nguyên và đánh dấu `certain: false`. **Lineage**: trống / giống mọi dòng / mỗi file một giá trị → bỏ (sheet thay đổi trong file được ghép vào `_source = file#Sheet`). **Kỳ thời gian** (`T10`, `Tháng 7`, `BH_05_26`, `T6 (đến 30-6)`, `Tuần 1 (01.07-06.07)`, tiêu đề `THÁNG 07/2025`; năm lấy từ tên file, năm 2 chữ số chỉ nhận khi khớp): bảng có cột ngày → kiểm tra **mọi ngày nằm trong kỳ** rồi bỏ; không có cột ngày → cột `Tháng`/`Quý`/`Kỳ` có kiểu (b18 chấm công: khoá thành (Mã NV, Tháng)). Cột ngày-trong-tháng + tháng thư mục → ngày đầy đủ (b14 `ngay`). **Thực thể** (thư mục/sheet theo chi nhánh, kho, NCC): tương ứng 1–1 với cột cùng bảng → bỏ (b18 Kho, b19 NCC); mọi giá trị có trong một cột ở bảng khác → lấy tên cột và cách viết có dấu (`CN_Quan1` → `Chi nhánh = Quận 1`); tiền tố quen (`CN_`, `Kho_`, `NCC_`) → đặt tên theo tiền tố, dấu khôi phục nếu dữ liệu có (b15: chưa có → `certain: false`). **File mô tả (optional)**: tài liệu tên README / MoTa / HuongDan / data dictionary… (md, pdf, docx) được đọc thành glossary: bảng markdown, `- term: meaning`, mệnh đề "cột X / Y là…" → mô tả cột/bảng (`COMMENT ON` trong DuckDB, `catalog.json`). |
| 8a Primary Key | `keys.py` | Tổ hợp nhỏ nhất (≤ 3 cột) unique và đủ; ưu tiên cột mã; không dùng cột đo (SL, giá, tiền). Không có → `_id` thay thế. |
| 8a Normalization | `normalize.py` | **Split** theo phụ thuộc hàm: cột mã lặp lại X xác định Y (mọi X một Y) → Y sang bảng mới khoá X (dòng → đơn → khách; dòng → sản phẩm). Lossless: join lại phải ra đúng từng giá trị (có check). **Merge** bảng tách ra vào danh mục có sẵn khi ≥ 90% khoá của nó có trong danh mục và không có giá trị mâu thuẫn. Hai bảng đều từ file (nhật ký sửa máy theo batch, sổ xuất hàng có mã là phiếu kho) **không gộp**: nối bằng FK. |
| 8a Relationship | `relations.py` | FK khi giá trị của cột nằm trong khoá (PK hoặc cột unique) của bảng khác; **tỉ lệ khớp theo dòng** là độ chính xác của kết nối, kèm giá trị mồ côi. Khoá của bảng file trỏ sang khoá bảng khác khi là phần mở rộng 1-1 (ít mã hơn, hoặc bằng mà ít cột hơn): `repair_log.Batch → shift_log`, `quote.Order → order_register`. Hoà điểm → bảng nhiều cột hơn. |
| 8b Refinement (tuỳ chọn) | `refine.py`, `../llm.py` | Bật bằng `--llm` (model local qua Ollama, mặc định `qwen3.5:4b`, đổi bằng `SSOT_LLM_URL` / `SSOT_LLM_MODEL`). (1) Mỗi lần 8a định tách, hỏi model Y có thật thuộc X không hay chỉ trùng hợp trong dữ liệu (khách chỉ mua một SKU): trùng hợp thì Y ở lại bảng. Chỉ có thể *bỏ* tách, không bao giờ mất dữ liệu. Đo trên 163 cặp của 21 bộ: bắt 9/9 trùng hợp, báo nhầm 3/154. (2) Tên bảng snake_case ASCII, không trùng; tên không hợp lệ thì giữ tên cũ. (3) Mô tả bảng và cột tiếng Việt → `COMMENT ON` + `catalog.json`; mô tả từ file của khách (glossary) được ưu tiên. Mọi quyết định ghi vào `storage/<b>/overrides.json` kèm lý do và nguồn (`llm` / `user`); lần chạy sau đọc lại file đó kể cả khi không có model, quyết định của `user` không bị ghi đè. Câu trả lời cache trong `storage/llm_cache.json`. |
| 9a Schema Graph | `graph.py` | `graph.json` (có `summary.refine` khi chạy 8b). |
| 10a Materialization | `materialize.py` | DDL; FK khớp 100% thành constraint (vòng FK: cắt một cạnh); nạp DuckDB theo thứ tự phụ thuộc; parquet + `catalog.json`. |

Check trong `graph.json → checks`: cân dòng (vào = ra + dedup + bản cũ), split lossless, merge không mâu
thuẫn, DB enforce được khoá, số dòng nạp, ngày nằm trong kỳ của sheet/tiêu đề/thư mục, thư mục
1–1 với cột trùng, kỳ của sheet nằm trong kỳ của file. `graph.json → context` ghi từng quyết định 7b
(giá trị gốc → diễn giải), `summary.context` có số cột chắc/chưa chắc và số dòng đúng kỳ. Ngưỡng ở `config.py` (`COLUMN_MATCH_MIN`, `GROUP_FIT_MIN`,
`FK_MIN_MATCH`, `ENTITY_MERGE_MIN`, `PK_MAX_COLUMNS`).

## Chưa xử lý (để bước sau)

- Schema Review bởi người (hiện chỉ có check tự động + ghi chú); chuẩn hoá đơn vị khi lệch ×1000.
- Khoá ghép làm determinant (b15: mã đơn chỉ duy nhất trong từng chi nhánh → chưa tách bảng đơn).
- 7b chưa làm: đơn vị tiền trong ghi chú ("Đơn vị tiền: đồng"), khôi phục dấu khi dữ liệu không có
  (b15 `Binh Thanh`, `Q1`), dùng ghi chú nghiệp vụ của file mô tả ("chỉ đơn Hoàn thành tính doanh thu")
  thành quy tắc — hiện chỉ gắn làm mô tả.
- Bảng ánh xạ mã cũ/mã mới (b19) mới chỉ lộ ra qua quan hệ theo tên.
- pdf/docx là chứng từ có field ngoài bảng (form, câu văn, dòng nhóm) → hiện ra SQL-free.
- File nén (.zip/.tar); file .xls/.doc cũ; PDF scan (không OCR ở đây).
- Chuẩn hoá giá trị trong ô: "Tên - SĐT" (b09), nhiều sản phẩm trong một ô (b09), đơn vị nghìn đồng
  (b20 Gò Vấp trước 15/04/2026) — hint nằm trong `inventory.json`.
