"""Tài liệu: lưu PDF, xếp hàng, parse ở luồng nền, ghi kết quả. Chưa dùng database — mỗi tài liệu 1 thư mục:

    storage/<sha256>/
        original.pdf
        status.json      {"file", "status", "created_at", "page_count", "error"}
        document.json    kết quả parse (app/parsing/output.py)
        document.md      Markdown tạo từ document.json — cho LLM / chunker

Mã tài liệu = sha256 nội dung → upload lại cùng file không parse lại; trùng tên khác nội dung không ghi đè.
Một luồng nền xử lý lần lượt (docling chỉ có 1 worker, chạy song song không nhanh hơn).
"""
import json
import logging
import queue
import re
import threading
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from app.core.config import DOCLING_THREADS, STORAGE_DIR
from app.parsing import DoclingClient, parse_pdf, render_html, render_markdown
from app.schemas.document import DocumentStatus

log = logging.getLogger(__name__)

_ID = re.compile(r"^[0-9a-f]{64}$")
_jobs: "queue.Queue[str | None]" = queue.Queue()
_lock = threading.Lock()         
_worker: threading.Thread | None = None


def submit(data: bytes, file_name: str) -> DocumentStatus:
    """Lưu PDF và xếp hàng parse. Đã có (đang chờ / đang chạy / xong) → trả trạng thái hiện tại."""
    doc_id = sha256(data).hexdigest()
    with _lock:
        current = _read_status(doc_id)
        if current and current.status != "failed":
            return current
        folder = _dir(doc_id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "original.pdf").write_bytes(data)
        status = DocumentStatus(id=doc_id, file=file_name, status="queued",
                                created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        _write_status(status)
    _jobs.put(doc_id)
    return status


def get(doc_id: str) -> DocumentStatus | None:
    return _read_status(doc_id) if _ID.match(doc_id) else None


def list_all() -> list[DocumentStatus]:
    found = [s for d in STORAGE_DIR.glob("*/") if (s := get(d.name))] if STORAGE_DIR.exists() else []
    return sorted(found, key=lambda s: s.created_at, reverse=True)


def result(doc_id: str) -> dict | None:
    """document.json của tài liệu đã parse xong (None nếu chưa có)."""
    path = _dir(doc_id) / "document.json"
    return json.loads(path.read_text(encoding="utf-8")) if _ID.match(doc_id) and path.exists() else None


def markdown(doc_id: str) -> str | None:
    path = _dir(doc_id) / "document.md"
    return path.read_text(encoding="utf-8") if _ID.match(doc_id) and path.exists() else None


def html(doc_id: str) -> str | None:
    d = result(doc_id)
    return render_html(d) if d else None


# ----------------------------------------------------------------------------- vòng đời (main.py gọi)
def start() -> None:
    """Bật luồng nền. Tài liệu còn dở từ lần chạy trước (queued / processing) được xếp hàng lại."""
    global _worker
    for s in list_all():
        if s.status in ("queued", "processing"):
            _jobs.put(s.id)
    _worker = threading.Thread(target=_run, name="document-parser", daemon=True)
    _worker.start()


def stop() -> None:
    _jobs.put(None)
    if _worker is not None:
        _worker.join(timeout=5)


# ----------------------------------------------------------------------------- luồng nền
def _run() -> None:
    docling = DoclingClient(threads=DOCLING_THREADS)
    if docling.available():
        try:
            docling.start()               # nạp model 1 lần (12–20 s) trước tài liệu đầu tiên
            log.info("docling worker sẵn sàng")
        except Exception:  # noqa: BLE001 — không có docling vẫn parse được bằng quy tắc
            log.exception("không khởi động được docling → chỉ parse bằng quy tắc")
    else:
        log.warning("chưa cài docling (pip install -r requirements.txt) → chỉ parse bằng quy tắc")
    try:
        while (doc_id := _jobs.get()) is not None:
            try:
                _process(doc_id, docling)
            except Exception:  # noqa: BLE001 — lỗi ngoài dự kiến không được làm chết luồng nền
                log.exception("lỗi khi xử lý tài liệu %s", doc_id)
    finally:
        docling.close()


def _process(doc_id: str, docling: DoclingClient) -> None:
    status = _read_status(doc_id)
    if status is None or status.status == "done":
        return
    _update(status, status="processing")
    folder = _dir(doc_id)
    try:
        d = parse_pdf(folder / "original.pdf", docling=docling, file_name=status.file)
        (folder / "document.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        (folder / "document.md").write_text(render_markdown(d), encoding="utf-8")
        _update(status, status="done", page_count=d["document"]["page_count"])
        log.info("đã parse %s (%s trang)", status.file, d["document"]["page_count"])
    except Exception as e:  # noqa: BLE001 — PDF hỏng / có mật khẩu… → báo lỗi cho người dùng
        log.exception("parse lỗi: %s", status.file)
        _update(status, status="failed", error=f"Không đọc được file PDF ({type(e).__name__}).")


# ----------------------------------------------------------------------------- status.json
def _dir(doc_id: str) -> Path:
    return STORAGE_DIR / doc_id


def _read_status(doc_id: str) -> DocumentStatus | None:
    path = _dir(doc_id) / "status.json"
    return DocumentStatus.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None


def _write_status(status: DocumentStatus) -> None:
    path = _dir(status.id) / "status.json"
    tmp = path.with_suffix(".tmp")                # ghi file tạm rồi đổi tên → không bao giờ đọc phải file dở
    tmp.write_text(status.model_dump_json(indent=1), encoding="utf-8")
    tmp.replace(path)


def _update(current: DocumentStatus, **changes) -> None:
    with _lock:
        _write_status(current.model_copy(update=changes))
