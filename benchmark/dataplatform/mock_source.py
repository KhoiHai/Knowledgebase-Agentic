"""Pretend to be the customer's data link: serve a folder at http://<this machine>:5123/data_raw/v1/

    .venv/Scripts/python mock_source.py ../datatest/business_20/data
    .venv/Scripts/python mock_source.py D:/somewhere/raw --port 5123 --prefix /data_raw/v1

The folder is served as a directory listing (a page of links), like a plain file server would.
Read-only; anything outside the folder or outside the prefix is 404.
"""
from __future__ import annotations

import argparse
import functools
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from run import lan_ip


class Handler(SimpleHTTPRequestHandler):
    prefix = "/data_raw/v1"

    def translate_path(self, path: str) -> str:
        p = urlsplit(path).path
        if p != self.prefix and not p.startswith(self.prefix + "/"):
            return os.path.join(self.directory, "\0outside")       # never exists -> 404
        return super().translate_path(p[len(self.prefix):] or "/")

    def log_message(self, fmt, *args):                               # one short line per request
        print(f"  {self.address_string()}  {fmt % args}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--host", default="0.0.0.0", help="0.0.0.0 = cả mạng LAN; 127.0.0.1 = chỉ máy này")
    ap.add_argument("--port", type=int, default=5123)
    ap.add_argument("--prefix", default="/data_raw/v1")
    args = ap.parse_args()
    folder = args.folder.resolve()
    if not folder.is_dir():
        raise SystemExit(f"Không thấy thư mục {folder}")
    Handler.prefix = "/" + args.prefix.strip("/")
    server = ThreadingHTTPServer((args.host, args.port), functools.partial(Handler, directory=str(folder)))
    print(f"\n  Source giả lập: {folder}")
    print(f"  Link:  http://{lan_ip() if args.host == '0.0.0.0' else args.host}:{args.port}{Handler.prefix}   (Ctrl+C để dừng)\n")
    server.serve_forever()
