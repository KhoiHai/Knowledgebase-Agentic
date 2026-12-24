"""Start the DataPlatform demo, reachable from every machine of the network.

    .venv/Scripts/python run.py              -> http://<this machine's IP>:8600
    .venv/Scripts/python run.py --port 9000
"""
from __future__ import annotations

import argparse
import socket
import sys

import uvicorn


def lan_ip() -> str:
    """The address other machines of the network use for this one (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0", help="0.0.0.0 = every network card (LAN); 127.0.0.1 = this machine only")
    ap.add_argument("--port", type=int, default=8600)
    args = ap.parse_args()
    print(f"\n  DataPlatform:  http://localhost:{args.port}   (máy này)")
    if args.host == "0.0.0.0":
        print(f"                 http://{lan_ip()}:{args.port}   (máy khác cùng mạng)\n")
    uvicorn.run("app.main:app", host=args.host, port=args.port, log_level="warning")
