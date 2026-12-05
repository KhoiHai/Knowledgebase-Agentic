"""Keeps one docling worker process (worker.py) alive for the lifetime of the server.

Docling is heavy (PyTorch, ~1.2 GB RAM, 12-20 s model load), so it runs in its own process: models load
once, and a hang or crash cannot take the server down. Protocol: one JSON object per line over stdin/stdout,
    {"pdf": "<path>", "page": 11}  ->  {"ok": true, "tables": [...]}
Any error or timeout returns None and the page keeps its plain text lines. Not thread-safe.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

log = logging.getLogger(__name__)
WORKER = Path(__file__).with_name("worker.py")


class DoclingClient:
    def __init__(self, threads: int | None = None, timeout: float = 180.0):
        self.threads = threads
        self.timeout = timeout
        self.proc: subprocess.Popen | None = None

    @staticmethod
    def available() -> bool:
        """Is docling installed in the venv?"""
        return importlib.util.find_spec("docling") is not None

    def start(self) -> None:
        """Start the worker. Tries offline first (models already downloaded), then online to download them."""
        env = dict(os.environ)
        if self.threads:
            env["DOCLING_THREADS"] = str(self.threads)
        try:
            self._launch({**env, "HF_HUB_OFFLINE": "1"})
        except RuntimeError:
            self.close()
            log.warning("docling: khởi động offline thất bại → thử lại có mạng (tải model)")
            self._launch(env)

    def _launch(self, env: dict) -> None:
        self.proc = subprocess.Popen([sys.executable, str(WORKER)], env=env, text=True, encoding="utf-8", bufsize=1,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        for line in self.proc.stdout:                  # skip log lines until the ready signal
            if line.startswith("{") and json.loads(line).get("ready"):
                return
        raise RuntimeError("worker docling không khởi động được")

    def tables(self, pdf: str | os.PathLike, page: int) -> list | None:
        """Docling tables of one page, or None on error / timeout (the worker is restarted on the next call)."""
        try:
            if self.proc is None or self.proc.poll() is not None:
                self.start()
            self.proc.stdin.write(json.dumps({"pdf": str(pdf), "page": page}) + "\n")
            self.proc.stdin.flush()
            reply: list[str] = []

            def read_reply() -> None:
                # docling may log to stdout: only a JSON line is the reply
                while True:
                    line = self.proc.stdout.readline()
                    if not line or line.lstrip().startswith("{"):
                        reply.append(line)
                        return

            reader = threading.Thread(target=read_reply, daemon=True)
            reader.start()
            reader.join(self.timeout)
            if not reply or not reply[0].strip():
                log.warning("docling: trang %s quá %ss → khởi động lại worker", page, self.timeout)
                self.close()
                return None
            msg = json.loads(reply[0])
            return msg["tables"] if msg.get("ok") else None
        except Exception:  # noqa: BLE001 - a docling failure must not break the document
            log.exception("docling: lỗi ở trang %s", page)
            return None

    def close(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
            except Exception:  # noqa: BLE001
                pass
            self.proc = None
