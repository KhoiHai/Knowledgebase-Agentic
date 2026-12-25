# DataPlatform (demo)

Web app theo yêu cầu của mentor: nhập **Source** (link dữ liệu thô của khách) và **Destination** (database
của khách), bấm **Verify** từng bên, bấm **Save Configs and Proceed**, rồi theo dõi tiến độ ở khu **Detail**:
parse tới đâu, bao nhiêu file thành công, còn bao nhiêu, file nào lỗi và lỗi gì.

App **không viết lại logic parse**: nó gọi thẳng `benchmark/ssot` (bước 1–10) và `benchmark/parsing`,
chỉ thêm hai đầu nối (Source, Destination), job chạy nền và giao diện.

## Flow

```
 Source (link / thư mục)                                             Destination (PostgreSQL / SQLite)
   │                                                                       ▲
   ▼                                                                       │
 1     Lấy file          source.py       tải từng file về runs/<job>/download│
 1b    Lưu raw           raw.py          file nguyên bản → Destination ─────┤ (trước khi parse)
                                         rồi xoá bản tải; các bước sau đọc  │
                                         raw TRONG Destination              │
 2–4   Kiểm kê           ssot.ingest     định dạng, sha256, file trùng      │
 5–6   Parse             ssot.pipeline   bảng → parquet · văn bản → json/md │
 7–10  Schema SSOT       ssot.schema     gom bảng, khoá chính, tách bảng,   │
                                         khoá ngoại                         │
 8b    Chunk + index     chunks.py       văn bản → đoạn; bảng tính → dòng   │
 9b    Embedding         (chưa làm)      bỏ qua, ghi rõ trong Detail        │
 10–11 Ghi               destination.py  ───────────────────────────────────┘
```

Trong Destination (PostgreSQL: tất cả nằm trong schema `dataplatform`):

| Bảng | Nội dung |
|---|---|
| các bảng SSOT (`ban_hang`, `hd`, `sp`…) | kết quả bước 7–10: PRIMARY KEY, FOREIGN KEY cho quan hệ khớp 100% |
| `dp_files` | mọi file nguồn: đường dẫn, định dạng, nhánh (sql / doc), trạng thái, lỗi |
| `dp_raw` | mọi file nguồn **nguyên bản**, ghi trước khi parse. SQLite: file nằm ở `<thư mục lưu>/raw/<đường dẫn>`, bảng ghi đường dẫn + sha256; Postgres: nội dung ở cột `bytea` |
| `dp_chunks` | chữ của mọi file để tìm kiếm: văn bản theo mục, bảng tính theo dòng (`kind` = doc / table); cột `folded` = chữ bỏ dấu, chữ thường; index từ khoá trên `folded` (Postgres: GIN; SQLite: FTS5). **Chưa có vector.** |

Trang **Tài liệu** (`#docs`) tìm trong `dp_chunks` và tên file: gõ một từ, một mã, nhấn Search → mọi file
có chứa nó, kèm đoạn trích, không phân biệt dấu (`hoa don` = `Hóa Đơn`); bấm tên file để mở file raw.
Link kết quả: `#docs?q=SO25-001`. API: `GET /api/search?q=`, `GET /api/raw?path=`.

Mỗi lần chạy thay các bảng cùng tên của lần trước, trong một transaction (lỗi giữa chừng thì không ghi gì).
Không đụng tới bảng khác trong database.

## Cấu trúc

```
dataplatform/
  run.py            chạy web app (mặc định cổng 8600, mở cho cả mạng LAN)
  mock_source.py    giả lập link dữ liệu của khách: phục vụ một thư mục tại :5123/data_raw/v1
  app/
    main.py         API: tải thư mục lên, verify Source / Destination, chọn thư mục, chạy job, xem tiến độ
    explore.py      chọn thư mục trên máy; kết quả parse của từng file (bảng + xem trước, cấu trúc tài liệu, chunk)
    source.py       đọc danh sách file từ link (trang liệt kê file hoặc JSON) hoặc thư mục; tải file
    destination.py  kết nối, verify (đăng nhập, quyền tạo bảng, pgvector), ghi kết quả
    jobs.py         job chạy nền: các bước ở trên, trạng thái từng file, nhật ký
    chunks.py       document.json → chunk; bảng (parquet của bước 6) → chunk theo dòng
    raw.py          lưu file nguyên bản vào Destination, đọc lại để parse, mở một file raw
    search.py       tìm file chứa một chữ (bỏ dấu, có đoạn trích)
  static/           giao diện (HTML + JS thuần, gọi API bằng đường dẫn tương đối /api/...)
  runs/             mỗi lần chạy một thư mục (storage của ssot, job.json) + config.json
```

## Chạy thử

```bash
cd benchmark/dataplatform
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt     # Linux/WSL: .venv/bin/python

# Cửa sổ 1: giả lập link của khách
.venv/Scripts/python mock_source.py ../datatest/business_20/data
#   -> Link:  http://<IP máy bạn>:5123/data_raw/v1

# Cửa sổ 2: web app
.venv/Scripts/python run.py
#   -> http://localhost:8600 (máy này) · http://<IP máy bạn>:8600 (máy khác cùng mạng)
```

Trên trang:
1. **Source**, hai cách:
   - **Tải thư mục lên**: kéo thả thư mục (hoặc bấm để chọn). File được tải vào `runs/uploads/<mã>/`, xong là tự verify.
     Không cần chạy `mock_source.py`.
   - **Link**: dán link ở cửa sổ 1 (hoặc một đường dẫn thư mục trên máy) → **Verify**.
2. **Destination**: chọn **thư mục lưu** (nút *Chọn…* duyệt thư mục trên máy, tạo được thư mục mới).
   Kết quả là file `dataplatform.sqlite` trong thư mục đó; verify tự chạy khi chọn.
3. **Save Configs and Proceed**. Config được lưu vào `runs/config.json`.

Phần Detail: thanh %, sơ đồ luồng chạy trực tiếp, và 3 tab:
- **File & kết quả parse**: cây thư mục; bấm một file để xem nó đi nhánh nào và vì sao, các bảng tìm được
  (xem trước 8 dòng), dòng của nó vào bảng SSOT nào (hoặc bị bỏ vì là bản cũ / trùng), hay với tài liệu:
  cấu trúc mục, bảng bên trong và các chunk.
- **Bảng & kết nối**: các bảng SSOT và khoá ngoại; bảng cha bên phải, bấm một bảng để chỉ xem kết nối của nó.
- **Nhật ký**.

Ghi vào PostgreSQL vẫn có trong code (`destination.py`, API nhận `kind: "postgresql"`), giao diện hiện chỉ để SQLite.

Chỉ muốn chạy trên máy mình (không mở ra mạng): thêm `--host 127.0.0.1` cho cả hai lệnh.

Kết quả đã chạy thử với business_20 (64 file, qua link giả lập, ghi vào SQLite): 64/64 file thành công,
10 bảng SSOT, 10/10 khoá ngoại khớp trọn vẹn, check 30/30, 220 chunk, khoảng 35 giây.

## PostgreSQL

Máy chưa có Postgres thì cài một trong các cách: bộ cài Windows (postgresql.org, chạy như service),
`sudo apt install postgresql` trong WSL, hoặc Docker. Tạo database rồi điền vào Destination:

```sql
CREATE DATABASE dataplatform_dest;
```

User cần quyền tạo schema/bảng trong database đó. Verify báo luôn database có `pgvector` để dùng cho bước
embedding sau này không.

## Cho máy khác cùng mạng xem

- `run.py` mặc định nghe trên `0.0.0.0`, nên máy khác vào được bằng `http://<IP máy bạn>:8600`
  (xem IP bằng `ipconfig`, dòng IPv4 Address).
- Lần đầu chạy, Windows Firewall hỏi: cho phép **Private network**. Không hỏi mà vẫn không vào được thì
  mở cổng 8600 (và 5123 nếu máy khác cần dùng link giả lập) trong Windows Defender Firewall.
- Trang chỉ sống khi máy bạn bật và `run.py` đang chạy; IP có thể đổi khi kết nối lại wifi.
- App **chưa có đăng nhập**: ai cùng mạng cũng mở được, tải thư mục lên và bấm chạy được. Đủ cho demo, chưa dùng thật.
- Máy khác **không** dùng được đường dẫn thư mục của máy bạn (Source là thư mục, nút *Chọn…*, thư mục lưu ngoài `runs/`):
  chỉ chính máy chạy app mới làm được. Máy khác tải thư mục lên và lưu vào thư mục con của `runs/`.

## Chưa làm

- Tìm theo nghĩa (cần embedding) — hiện chỉ tìm đúng chữ. Bảng tính lớn: chỉ index 20.000 dòng đầu mỗi file.
- Postgres: phần raw (bytea) và search chưa chạy thử được (máy này chưa có psycopg / server).
- Embedding + vector (bước 9b): cần chọn model; Postgres cần extension `pgvector`.
- File nén .zip / .tar ở Source; link cần đăng nhập (token, user/password).
- Chạy lại chỉ các file mới (hiện mỗi lần chạy là làm lại từ đầu).
- Đăng nhập, phân quyền; mã hoá password nếu cần lưu.
- Một lúc chỉ chạy một job; trạng thái job mất khi tắt server (job.json vẫn còn trong runs/).
