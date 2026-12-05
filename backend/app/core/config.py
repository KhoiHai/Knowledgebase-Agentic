import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR / ".env")


# LLM Configuration
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://mkp-api.fptcloud.com")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "Qwen3.6-27B")

# File-Upload Configuration
STORAGE_DIR = BACKEND_DIR / os.getenv("STORAGE_DIR", "storage")
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "50"))
DOCLING_THREADS = int(os.getenv("DOCLING_THREADS", "0")) or None  