from typing import Literal

from pydantic import BaseModel

DocStatus = Literal["queued", "processing", "done", "failed"]


class DocumentStatus(BaseModel):
    id: str                          # sha256 hashing the plot of the document 
    file: str                        # orignal file name
    status: DocStatus
    created_at: str
    page_count: int | None = None    # number of pages when the document status is done
    error: str | None = None         # error occours when the document status is failed
