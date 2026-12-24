"""Steps 1-4: ingest a folder, list it as an inventory, upload raw files to storage."""
from .inventory import FileRecord, scan
from .storage import LocalStorage

__all__ = ["FileRecord", "LocalStorage", "scan"]
