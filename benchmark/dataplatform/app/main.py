"""HTTP API + the page.

    POST /api/uploads                      -> a new upload folder {id}
    PUT  /api/uploads/{id}/file?path=...   body = the file's bytes (one request per file)
    POST /api/source/verify        {url}   -> can we reach it, how many files ("upload:<id>" for an upload)
    POST /api/destination/verify   {...}   -> can we create the database there
    GET  /api/fs?path=...                  -> sub-folders, for the Destination folder picker (this machine only)
    POST /api/fs/mkdir             {path, name}
    POST /api/run                  {source, destination}  -> save the config, start a job
    GET  /api/config                                      -> last saved config (never a password)
    GET  /api/jobs/latest, /api/jobs/{id}                 -> progress for the Detail area (polled)
    GET  /api/jobs/{id}/file?path=...                     -> how one file was parsed
    GET  /api/search?q=...                                -> files of the Destination containing a text
    GET  /api/raw?path=...                                -> one raw file, as stored in the Destination

The page calls the API with relative paths (/api/...), so it works from any machine of the network.
Paths of this machine (a local Source folder, the Destination folder, the folder picker) are only
accepted from this machine itself: another machine can upload a folder, and its results go to runs/.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import uuid
from pathlib import Path, PurePosixPath
from typing import Literal

import mimetypes
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import destination, explore, jobs, raw, schemadoc, search, source
from .paths import CONFIG_FILE, RUNS_DIR, STATIC_DIR

app = FastAPI(title="DataPlatform demo")
PASSWORD = os.environ.get("DP_PASSWORD", "")      # set it before opening the app to other networks


@app.middleware("http")
async def _password(request: Request, call_next):
    """With DP_PASSWORD set, every page and API asks for it (HTTP Basic: any user name)."""
    if PASSWORD:
        given = ""
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("basic "):
            try:
                given = base64.b64decode(auth[6:]).decode("utf-8", "replace").partition(":")[2]
            except ValueError:
                given = ""
        if not secrets.compare_digest(given.encode(), PASSWORD.encode()):
            return Response("Cần mật khẩu", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="DataPlatform", charset="UTF-8"'})
    return await call_next(request)
RUNS_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS = RUNS_DIR / "uploads"
MAX_FILE = 1 << 30          # 1 GiB per uploaded file
_UID = re.compile(r"^[0-9a-f]{12}$")


class SourceIn(BaseModel):
    url: str = Field(max_length=2000)


class DestIn(BaseModel):
    kind: Literal["postgresql", "sqlite"] = "sqlite"
    host: str = Field("", max_length=255)
    port: int = Field(5432, ge=1, le=65535)
    database: str = Field("", max_length=255)
    user: str = Field("", max_length=255)
    password: str = Field("", max_length=1000)
    schema_name: str = Field("dataplatform", max_length=63, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    path: str = Field("", max_length=1000)

    def config(self) -> destination.DestConfig:
        return destination.DestConfig(**self.model_dump())


class RunIn(BaseModel):
    source: SourceIn
    destination: DestIn


class MkdirIn(BaseModel):
    path: str = Field(max_length=1000)
    name: str = Field(max_length=200)


_PROXY_HEADERS = ("x-forwarded-for", "x-real-ip", "forwarded", "cf-connecting-ip")


def _is_local(req: Request) -> bool:
    """A person at this machine. A request through a tunnel or a reverse proxy also comes from
    127.0.0.1: the proxy's headers show it is someone else."""
    if any(h in req.headers for h in _PROXY_HEADERS):
        return False
    return bool(req.client) and req.client.host in ("127.0.0.1", "::1", "localhost", "testclient")


def _only_local(req: Request) -> None:
    if not _is_local(req):
        raise HTTPException(403, "Chỉ dùng được trên chính máy chạy app")


def _upload_dir(uid: str) -> Path:
    if not _UID.match(uid):
        raise HTTPException(400, "Mã tải lên không hợp lệ")
    return UPLOADS / uid


def _source(value: str, req: Request) -> tuple[str, str]:
    """Source box value -> (what source.py reads, label shown to the user)."""
    v = value.strip().strip('"')
    if v.startswith("upload:"):
        d = _upload_dir(v[7:])
        if not d.is_dir():
            raise HTTPException(404, "Thư mục tải lên không còn trên máy chủ, hãy tải lên lại")
        return str(d), "Thư mục tải lên"
    if v and not source._is_url(v) and not _is_local(req):
        raise HTTPException(403, "Máy khác không dùng được đường dẫn thư mục: hãy tải thư mục lên hoặc dùng link")
    return v, v


def _dest(body: DestIn, req: Request) -> destination.DestConfig:
    cfg = body.config()
    if cfg.kind == "sqlite" and not _is_local(req):
        p = PurePosixPath(cfg.path.replace("\\", "/"))
        if p.is_absolute() or ":" in cfg.path or ".." in p.parts:
            raise HTTPException(403, "Máy khác chỉ lưu được vào thư mục runs/ của app")
    return cfg


# ---------------------------------------------------------------- upload
def _cleanup_uploads(keep: str) -> None:
    """Keep only the new upload, the one in the saved config and the one a running job reads."""
    used = {keep}
    if CONFIG_FILE.exists():
        used.add(str(json.loads(CONFIG_FILE.read_text(encoding="utf-8")).get("source", ""))[7:])
    run = jobs.get(jobs._running) if jobs._running else None
    if run:
        used.add(Path(run.source_value).name)
    for d in UPLOADS.glob("*"):
        if d.is_dir() and d.name not in used:
            shutil.rmtree(d, ignore_errors=True)


@app.post("/api/uploads")
def new_upload() -> dict:
    uid = uuid.uuid4().hex[:12]
    (UPLOADS / uid).mkdir(parents=True, exist_ok=True)
    _cleanup_uploads(uid)
    return {"id": uid}


@app.put("/api/uploads/{uid}/file")
async def upload_file(uid: str, path: str, request: Request) -> dict:
    d = _upload_dir(uid)
    if not d.is_dir():
        raise HTTPException(404, "Không có thư mục tải lên này")
    try:
        rel = source._safe_rel(path.replace("\\", "/"))
    except source.SourceError as e:
        raise HTTPException(400, str(e)) from e
    dst = d / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    with open(dst, "wb") as f:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_FILE:
                f.close()
                dst.unlink(missing_ok=True)
                raise HTTPException(413, "File lớn hơn 1 GB")
            f.write(chunk)
    return {"ok": True, "size": size}


# ---------------------------------------------------------------- verify, folders
@app.post("/api/source/verify")
def verify_source(body: SourceIn, request: Request) -> dict:
    value, label = _source(body.url, request)
    r = source.verify(value)
    if r.get("ok") and body.url.startswith("upload:"):
        r["message"] = f"Đã tải lên {r['files']} file"
        r.pop("root", None)
    return r


@app.post("/api/destination/verify")
def verify_destination(body: DestIn, request: Request) -> dict:
    return destination.verify(_dest(body, request))


@app.get("/api/fs")
def browse(request: Request, path: str = "") -> dict:
    _only_local(request)
    try:
        return explore.browse(path)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/fs/mkdir")
def mkdir(body: MkdirIn, request: Request) -> dict:
    _only_local(request)
    try:
        return {"path": explore.make_dir(body.path, body.name)}
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from e


# ---------------------------------------------------------------- run
@app.get("/api/config")
def get_config(request: Request) -> dict:
    cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8")) if CONFIG_FILE.exists() else {}
    cfg["local"] = _is_local(request)
    return cfg


@app.post("/api/run")
def run(body: RunIn, request: Request) -> dict:
    value, label = _source(body.source.url, request)
    cfg = _dest(body.destination, request)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps({"source": body.source.url, "destination": cfg.public()},
                                      ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        job = jobs.start(value, cfg, label)
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    return {"job_id": job.id}


@app.get("/api/jobs/latest")
def latest_job() -> dict:
    job = jobs.latest()
    return jobs.snapshot(job) if job else {}


def _job(job_id: str) -> jobs.Job:
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Không có lượt chạy này")
    return job


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    return jobs.snapshot(_job(job_id))


@app.get("/api/jobs/{job_id}/file")
def job_file(job_id: str, path: str) -> dict:
    job = _job(job_id)
    if path not in job.files:
        raise HTTPException(404, "File không thuộc lượt chạy này")
    return explore.file_detail(job.dir / "storage", path)


# ---------------------------------------------------------------- search (Document page)
@app.get("/api/jobs/{job_id}/schema")
def job_schema(job_id: str) -> dict:
    """The schema as Markdown, one document per table; asked again by the page when step 8b describes."""
    job = _job(job_id)
    docs = schemadoc.build(job.dir / "storage")
    stage = next((s for s in job.stages if s["key"] == "describe"), {})
    return {"tables": [{"name": t, "markdown": md, "described": schemadoc.described(md)} for t, md in docs.items()],
            "describe": {"status": stage.get("status"), "detail": stage.get("detail")}}


@app.get("/api/jobs/{job_id}/schema.md")
def job_schema_md(job_id: str) -> Response:
    job = _job(job_id)
    docs = schemadoc.build(job.dir / "storage")
    if not docs:
        raise HTTPException(404, "Lượt chạy này chưa có schema")
    return Response(schemadoc.joined(docs, job.id), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="schema-{job.id}.md"'})


def _searched() -> destination.DestConfig:
    """The Destination of the last run: the one in memory (it has the password), else the saved one."""
    job = jobs.latest()
    if job and job.cfg:
        return job.cfg
    if CONFIG_FILE.exists():
        d = json.loads(CONFIG_FILE.read_text(encoding="utf-8")).get("destination") or {}
        if d.get("kind") == "sqlite" and d.get("path"):
            return destination.DestConfig(kind="sqlite", path=d["path"])
    raise HTTPException(409, "Chưa có dữ liệu để tìm: hãy chạy một lượt nạp dữ liệu trước")


@app.get("/api/search")
def search_files(q: str = "", limit: int = 200) -> dict:
    cfg = _searched()
    try:
        out = search.search(cfg, q[:200], max(1, min(limit, 1000)))
    except Exception as e:                                       # noqa: BLE001 - shown on the page
        raise HTTPException(409, f"Không đọc được Destination ({cfg.label()}): {destination._friendly(e)}") from e
    return {**out, "destination": cfg.label()}


@app.get("/api/raw")
def raw_file(path: str):
    try:
        data, name = raw.open_raw(_searched(), path)
    except raw.RawError as e:
        raise HTTPException(404, str(e)) from e
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    inline = kind.startswith(("text/", "image/")) or kind == "application/pdf"
    return Response(data, media_type=kind, headers={
        "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(name)}",
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
