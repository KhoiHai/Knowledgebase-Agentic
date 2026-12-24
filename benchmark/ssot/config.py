"""Paths and tunable thresholds of the SSOT pipeline (steps 1-6)."""
from __future__ import annotations

from pathlib import Path

PIPELINE_VERSION = "0.1.0"

BENCHMARK_DIR = Path(__file__).resolve().parents[1]
DATATEST_DIR = BENCHMARK_DIR / "datatest"
DEFAULT_STORAGE_DIR = BENCHMARK_DIR / "storage"

# Format router: extension -> format, confirmed by content sniffing for binary formats.
TABULAR_FORMATS = ("xlsx", "csv")        # always SQL-related (assumption of the design)
DOCUMENT_FORMATS = ("pdf", "docx")       # classified per file: SQL-related or SQL-free
TEXT_FORMATS = ("txt",)                  # always SQL-free
EXTENSIONS = {
    ".xlsx": "xlsx", ".xlsm": "xlsx",
    ".csv": "csv", ".tsv": "csv",
    ".pdf": "pdf",
    ".docx": "docx", ".docm": "docx",
    ".txt": "txt", ".md": "txt",
}
IGNORED_PREFIXES = ("~$", ".")           # Office lock files, hidden files

# Table detection
MAX_HEADER_ROWS = 3
TYPE_CONVERT_MIN_RATIO = 0.95            # share of values that must parse before a column gets a typed dtype
SUMMARY_MAX_SIZE_RATIO = 0.2             # a summary table has at most 20% of the rows of the detail table
MAX_ISSUE_SAMPLES = 10

# A PDF / DOCX is SQL-related only when it is one full table (see routing/classifier.py)
DOC_MAX_HEADINGS = 1                     # its title
DOC_MAX_PARAGRAPHS = 1                   # one note line, e.g. 'Đơn vị tính: VNĐ'
DOC_MIN_TABLE_COLUMNS = 3                # 2 columns is a 'label | value' sheet

# Relation schema building (steps 7-10, see schema/)
COLUMN_MATCH_MIN = 0.6                   # similarity for two columns to be the same column
GROUP_FIT_MIN = 0.6                      # share of the narrower table's columns matched to merge two tables
CODE_LIKE_MIN = 0.8                      # share of values with a digit for a text column to be a code
FK_MIN_MATCH = 0.5                       # share of distinct values found in the parent to propose a FK
FK_CONFIRMED = 1.0                       # only fully matching FKs become constraints in the DDL
ENTITY_MERGE_MIN = 0.9                   # key overlap for two entity tables to be merged
PK_MAX_COLUMNS = 3
