"""Source: where the customer's raw files are.

Two kinds of value are accepted in the Source box:
  - a link, e.g. http://192.168.219.10:5123/data_raw/v1  (the customer's case)
    The link may answer with a directory listing (HTML page of links, like nginx autoindex or
    `python -m http.server`) or with JSON: a list of paths, or {"files": [...]} of paths or
    {"path": ...} objects. Sub-folders of a listing are followed.
  - a folder on this machine, e.g. D:/data/business_20  (handy while testing)

verify() lists the files without downloading them; fetch() downloads them into the job folder,
keeping their relative paths (folder names are metadata for the pipeline).
"""
from __future__ import annotations

import json
import shutil
import socket
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urljoin, urlsplit

TIMEOUT = 8               # seconds per request
MAX_FILES = 20000
MAX_DEPTH = 12


class SourceError(Exception):
    """A message that can be shown to the user as it is."""


@dataclass
class RemoteFile:
    rel_path: str         # posix path relative to the source root: the file's id
    location: str         # URL or local path


def _is_url(value: str) -> bool:
    return value.lower().startswith(("http://", "https://")) or (
        not Path(value).exists() and ":" in value.split("/")[0])          # 192.168.1.5:5123/...


def _normalize_url(value: str) -> str:
    url = value if value.lower().startswith(("http://", "https://")) else "http://" + value
    return url if url.endswith("/") else url + "/"


def _safe_rel(rel: str) -> str:
    """Refuse paths that would escape the job folder (../, absolute paths)."""
    p = PurePosixPath(rel.lstrip("/"))
    if not p.parts or any(part in ("..", "") for part in p.parts) or ":" in p.parts[0]:
        raise SourceError(f"Đường dẫn file không hợp lệ: {rel!r}")
    return p.as_posix()


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href and not href.startswith(("?", "#", "mailto:", "javascript:")):
                self.hrefs.append(href)


def _get(url: str) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "dataplatform-demo"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.read(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        raise SourceError(f"Link trả về lỗi HTTP {e.code} ({e.reason}) tại {url}") from e
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, socket.timeout) or "timed out" in str(reason):
            raise SourceError(f"Hết thời gian chờ ({TIMEOUT}s): máy {urlsplit(url).netloc} không trả lời") from e
        if isinstance(reason, ConnectionRefusedError) or "refused" in str(reason).lower():
            raise SourceError(f"Máy {urlsplit(url).netloc} từ chối kết nối: sai cổng hoặc server chưa chạy") from e
        raise SourceError(f"Không kết nối được {urlsplit(url).netloc}: {reason}") from e
    except (TimeoutError, socket.timeout) as e:
        raise SourceError(f"Hết thời gian chờ ({TIMEOUT}s) khi đọc {url}") from e


def _list_url(root: str) -> list[RemoteFile]:
    files: list[RemoteFile] = []
    seen: set[str] = set()

    def walk(url: str, depth: int) -> None:
        if url in seen or depth > MAX_DEPTH or len(files) >= MAX_FILES:
            return
        seen.add(url)
        body, ctype = _get(url)
        if "json" in ctype or body.lstrip()[:1] in (b"[", b"{"):
            try:
                data = json.loads(body)
            except ValueError as e:
                raise SourceError(f"Link trả về JSON không đọc được: {e}") from e
            items = data.get("files", []) if isinstance(data, dict) else data
            for it in items:
                path = it.get("path") if isinstance(it, dict) else it
                if isinstance(path, str):
                    loc = it.get("url") if isinstance(it, dict) and it.get("url") else urljoin(url, path)
                    files.append(RemoteFile(_safe_rel(path), loc))
            return
        if "html" not in ctype and b"<a" not in body[:20000].lower():
            raise SourceError("Link không phải danh sách file (không có liên kết nào, không phải JSON)")
        parser = _Links()
        parser.feed(body.decode("utf-8", errors="replace"))
        for href in parser.hrefs:
            target = urljoin(url, href)
            if not target.startswith(root) or target == url:
                continue                                 # parent folder, other sites
            rel = unquote(target[len(root):])
            if target.endswith("/"):
                walk(target, depth + 1)
            elif not PurePosixPath(rel).name.startswith("."):
                files.append(RemoteFile(_safe_rel(rel), target))

    walk(root, 0)
    return files


def _list_folder(root: Path) -> list[RemoteFile]:
    return [RemoteFile(p.relative_to(root).as_posix(), str(p))
            for p in sorted(root.rglob("*")) if p.is_file()][:MAX_FILES]


def list_files(value: str) -> tuple[str, list[RemoteFile]]:
    value = value.strip().strip('"')
    if not value:
        raise SourceError("Chưa nhập Source")
    if _is_url(value):
        root = _normalize_url(value)
        return root, _list_url(root)
    root = Path(value).expanduser()
    if not root.is_dir():
        raise SourceError(f"Không thấy thư mục {root}")
    return str(root.resolve()), _list_folder(root.resolve())


def verify(value: str) -> dict:
    try:
        root, files = list_files(value)
    except SourceError as e:
        return {"ok": False, "message": str(e)}
    if not files:
        return {"ok": False, "message": "Kết nối được nhưng không thấy file nào"}
    exts = Counter((PurePosixPath(f.rel_path).suffix.lower() or "(không đuôi)") for f in files)
    return {"ok": True, "root": root, "files": len(files),
            "formats": dict(exts.most_common()), "sample": [f.rel_path for f in files[:5]],
            "message": f"Kết nối được, thấy {len(files)} file"}


def fetch(f: RemoteFile, dest_root: Path) -> Path:
    dst = dest_root / f.rel_path
    dst.parent.mkdir(parents=True, exist_ok=True)
    if f.location.lower().startswith(("http://", "https://")):
        body, _ = _get(f.location)
        dst.write_bytes(body)
    else:
        shutil.copy2(f.location, dst)
    return dst
