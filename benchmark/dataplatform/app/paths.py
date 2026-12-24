"""Where things are. Importing this module also makes benchmark/ssot and benchmark/parsing importable."""
from __future__ import annotations

import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]          # benchmark/dataplatform
BENCHMARK_DIR = APP_DIR.parent                         # benchmark/ (holds ssot/ and parsing/)
RUNS_DIR = APP_DIR / "runs"                            # one folder per job + the saved config
STATIC_DIR = APP_DIR / "static"
CONFIG_FILE = RUNS_DIR / "config.json"

if str(BENCHMARK_DIR) not in sys.path:
    sys.path.insert(0, str(BENCHMARK_DIR))
