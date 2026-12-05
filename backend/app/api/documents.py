from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse

from app.core.config import MAX_UPLOAD_MB
from app.schemas.document import DocumentStatus
from app.services import document_service

router = APIRouter(prefix="/api/documents", tags=["documents"])


@router.post("", status_code=202, response_model=DocumentStatus)
async def upload(file: UploadFile) -> DocumentStatus:
    """
    Receiving file multi-part and return queued when parsing
    """
    data = await file.read()
    if not data:
        raise HTTPException(400, "File rỗng.")
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File lớn hơn {MAX_UPLOAD_MB} MB.")
    if not data.startswith(b"%PDF-"):       # xem nội dung thật, không tin đuôi .pdf
        raise HTTPException(400, "File không phải PDF.")
    return document_service.submit(data, file.filename or "document.pdf")


@router.get("", response_model=list[DocumentStatus])
def list_documents() -> list[DocumentStatus]:
    return document_service.list_all()


@router.get("/{doc_id}", response_model=DocumentStatus)
def get_status(doc_id: str) -> DocumentStatus:
    status = document_service.get(doc_id)
    if status is None:
        raise HTTPException(404, "Không tìm thấy tài liệu.")
    return status


@router.get("/{doc_id}/json")
def get_json(doc_id: str) -> dict:
    return _ready(document_service.result(doc_id))


@router.get("/{doc_id}/markdown", response_class=PlainTextResponse)
def get_markdown(doc_id: str) -> str:
    return _ready(document_service.markdown(doc_id))


@router.get("/{doc_id}/html", response_class=HTMLResponse)
def get_html(doc_id: str) -> str:
    return _ready(document_service.html(doc_id))


def _ready(content):
    if content is None:
        raise HTTPException(404, "Tài liệu không tồn tại hoặc chưa xử lý xong.")
    return content
