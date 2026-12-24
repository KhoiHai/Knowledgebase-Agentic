"""Initial Single-Source-of-Truth parsing (steps 1-6): raw business files -> parquet tables + documents."""
from .pipeline import process, run

__all__ = ["process", "run"]
