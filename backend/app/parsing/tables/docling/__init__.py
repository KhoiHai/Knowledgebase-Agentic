"""Borderless tables via docling: router.py picks regions and maps results back, client.py drives worker.py."""
from .client import DoclingClient
from .router import find_borderless_regions, to_tables

__all__ = ["DoclingClient", "find_borderless_regions", "to_tables"]
