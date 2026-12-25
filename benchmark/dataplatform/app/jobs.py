"""A run of the platform: Source -> ssot pipeline -> Destination, in a background thread.

Stages (shown in the Detail area, with the step numbers of the design diagram):
    fetch      1      download the files of the Source into runs/<job>/download (a staging copy)
    raw        1b     store them, byte for byte, in the Destination (raw.py); the staging copy is
                      deleted and everything after reads the raw files of the Destination
    inventory  2-4    list, hash, deduplicate, keep originals (ssot.ingest)
    parse      5-6    route each file and parse it (ssot.pipeline.process): tables -> parquet,
                      documents -> document.json / .md
    schema     7-10   relational schema: grouping, keys, normalization, foreign keys (ssot.schema)
    chunk      8b     documents -> text chunks, spreadsheets -> row chunks (for the search)
    embed      9b     not done yet: skipped
    write      10-11  everything into the Destination
    describe   8b     (with SSOT_LLM=1) table names and descriptions by the local model, asked after the
                      write so the schema is there first; then the SSOT tables are written again

The job state is kept in memory for the API and saved to runs/<job>/job.json after each stage.
One file that fails does not stop the run; it is listed with its error.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import traceback
import uuid
import warnings
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import destination as dest_mod
from . import raw as raw_mod
from . import source as source_mod
from .chunks import storage_chunks, table_chunks
from .paths import RUNS_DIR

from ssot.ingest import LocalStorage, scan                # noqa: E402  (paths.py made it importable)
from ssot.pipeline import process                          # noqa: E402
from ssot.llm import connect as llm_connect               # noqa: E402
from ssot.schema import build_schema                       # noqa: E402

USE_LLM = os.environ.get("SSOT_LLM", "") not in ("", "0")  # step 8b with the local model (Ollama)

STAGES = [            # key, label, step of the design diagram, share of the overall progress bar
    ("fetch", "Lấy file từ Source", "1", 10),
    ("raw", "Lưu raw vào Destination", "1b", 5),
    ("inventory", "Kiểm kê: định dạng, hash, file trùng", "2–4", 5),
    ("parse", "Phân loại và parse từng file", "5–6", 45),
    ("schema", "Dựng schema quan hệ (SSOT)", "7–10", 20),
    ("chunk", "Chia văn bản thành chunk", "8b", 5),
    ("embed", "Embedding (vector)", "9b", 0),
    ("write", "Ghi vào Destination", "10–11", 15),
    ("describe", "Mô tả bảng (LLM)", "8b", 10),
]


@dataclass
class FileRow:
    path: str
    status: str = "pending"     # pending downloaded parsing parsed failed duplicate unsupported
    format: str | None = None
    route: str | None = None    # sql | doc
    detail: str | None = None
    error: str | None = None
    stage: str | None = None    # stage where it failed


@dataclass
class Job:
    id: str
    source: str                 # label shown on the page
    destination: str
    source_value: str = ""      # what source.py reads (URL or folder)
    started: float = field(default_factory=time.time)
    finished: float | None = None
    status: str = "running"     # running done failed
    error: str | None = None
    stages: list[dict] = field(default_factory=lambda: [
        {"key": k, "label": label, "step": step, "weight": w, "status": "pending", "detail": None,
         "seconds": None, "done": 0, "total": 0}
        for k, label, step, w in STAGES])
    files: dict[str, FileRow] = field(default_factory=dict)
    log: list[list] = field(default_factory=list)
    result: dict = field(default_factory=dict)
    cfg: dest_mod.DestConfig | None = field(default=None, repr=False)   # for the search; never saved

    @property
    def dir(self) -> Path:
        return RUNS_DIR / self.id


_jobs: dict[str, Job] = {}
_lock = threading.Lock()
_running: str | None = None


def _counts(job: Job) -> dict:
    c = {"total": len(job.files), "parsed": 0, "failed": 0, "skipped": 0, "remaining": 0, "sql": 0, "doc": 0}
    for f in job.files.values():
        if f.status == "parsed":
            c["parsed"] += 1
            c[f.route or "sql"] = c.get(f.route or "sql", 0) + 1
        elif f.status == "failed":
            c["failed"] += 1
        elif f.status in ("duplicate", "unsupported"):
            c["skipped"] += 1
        else:
            c["remaining"] += 1
    return c


def _progress(job: Job) -> float:
    """Overall % for the progress bar: finished stages count whole, the running one by its files."""
    if job.status == "done":
        return 100.0
    total = sum(s["weight"] for s in job.stages) or 1
    got = 0.0
    for s in job.stages:
        if s["status"] in ("done", "skipped"):
            got += s["weight"]
        elif s["status"] == "running":
            got += s["weight"] * (s["done"] / s["total"] if s["total"] else 0.3)
    return round(100 * got / total, 1)


def snapshot(job: Job) -> dict:
    with _lock:
        files = [asdict(f) for f in job.files.values()]
        return {"id": job.id, "source": job.source, "destination": job.destination,
                "started": job.started, "finished": job.finished, "status": job.status, "error": job.error,
                "stages": [dict(s) for s in job.stages], "counts": _counts(job), "files": files,
                "progress": _progress(job),
                "log": job.log[-200:], "result": job.result}


def get(job_id: str) -> Job | None:
    return _jobs.get(job_id)


def latest() -> Job | None:
    return max(_jobs.values(), key=lambda j: j.started, default=None)


def _say(job: Job, msg: str) -> None:
    with _lock:
        job.log.append([time.strftime("%H:%M:%S"), msg])


def _save(job: Job) -> None:
    job.dir.mkdir(parents=True, exist_ok=True)
    (job.dir / "job.json").write_text(json.dumps(snapshot(job), ensure_ascii=False, indent=1), encoding="utf-8")


class _Stage:
    """with _Stage(job, 'parse') as st: ... st.detail = '...'"""

    def __init__(self, job: Job, key: str):
        self.job, self.s = job, next(s for s in job.stages if s["key"] == key)
        self.detail: str | None = None

    def __enter__(self):
        with _lock:
            self.s["status"] = "running"
        self.t0 = time.perf_counter()
        _say(self.job, f"▶ {self.s['label']}")
        return self

    def __exit__(self, exc_type, exc, tb):
        with _lock:
            self.s["seconds"] = round(time.perf_counter() - self.t0, 1)
            self.s["status"] = "failed" if exc else "done"
            self.s["detail"] = f"{type(exc).__name__}: {exc}" if exc else self.detail
        _say(self.job, (f"✗ {self.s['label']}: {exc}" if exc else f"✓ {self.s['label']}")
             + (f" ({self.detail})" if self.detail and not exc else ""))
        _save(self.job)
        return False


def _tick(st: "_Stage", done: int, total: int, detail: str | None = None) -> None:
    with _lock:
        st.s["done"], st.s["total"] = done, total
        if detail is not None:
            st.s["detail"] = detail


def _set(job: Job, path: str, **kw) -> None:
    with _lock:
        row = job.files.setdefault(path, FileRow(path))
        for k, v in kw.items():
            setattr(row, k, v)


def _run(job: Job, source_value: str, cfg: dest_mod.DestConfig) -> None:
    download, storage = job.dir / "download", job.dir / "storage"
    job.cfg = cfg
    try:
        # 1 fetch
        with _Stage(job, "fetch") as st:
            _, files = source_mod.list_files(source_value)
            for f in files:
                _set(job, f.rel_path)
            ok = 0
            for i, f in enumerate(files):
                _tick(st, i, len(files), f"{i}/{len(files)}: {f.rel_path}")
                try:
                    source_mod.fetch(f, download)
                    _set(job, f.rel_path, status="downloaded")
                    ok += 1
                except Exception as e:                                  # noqa: BLE001
                    _set(job, f.rel_path, status="failed", error=str(e), stage="fetch")
            _tick(st, len(files), len(files))
            st.detail = f"{ok}/{len(files)} file"
            if not ok:
                raise RuntimeError("không lấy được file nào")
            fetched = [f.rel_path for f in files if job.files[f.rel_path].status == "downloaded"]

        # 1b raw: into the Destination first, then parse what the Destination holds
        with _Stage(job, "raw") as st:
            job.result["raw"] = raw_mod.store(cfg, download, fetched, lambda m: _say(job, "  " + m))
            src_dir = raw_mod.parse_input(cfg, job.dir / "source")
            shutil.rmtree(download, ignore_errors=True)
            st.detail = f"{len(fetched)} file → {job.result['raw']['where']}"

        # 2-4 inventory
        with _Stage(job, "inventory") as st:
            store = LocalStorage(storage)
            store.reset_outputs()
            records = scan(src_dir)
            for rec in records:
                if rec.status != "unsupported":
                    store.upload(src_dir / rec.rel_path, rec)
                if rec.status == "duplicate":
                    _set(job, rec.rel_path, status="duplicate", format=rec.format, detail=f"giống hệt {rec.duplicate_of}")
                elif rec.status == "unsupported":
                    _set(job, rec.rel_path, status="unsupported", detail="định dạng chưa hỗ trợ (hoặc đuôi file không khớp nội dung)")
                else:
                    _set(job, rec.rel_path, format=rec.format)
            store.write_inventory(src_dir, records)
            dup = sum(r.status == "duplicate" for r in records)
            uns = sum(r.status == "unsupported" for r in records)
            st.detail = f"{len(records)} file · {dup} trùng · {uns} chưa hỗ trợ"

        # 5-6 parse
        with _Stage(job, "parse") as st:
            todo = [r for r in records if r.status == "listed"]
            _tick(st, 0, len(todo))
            job.result["flow"] = {"listed": len(todo)}
            for i, rec in enumerate(todo, 1):
                _set(job, rec.rel_path, status="parsing")
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    try:
                        process(rec, src_dir / rec.rel_path, store)
                        what = (f"{rec.stats.get('tables', 0)} bảng, {rec.stats.get('rows', 0)} dòng" if rec.route == "sql"
                                else f"{rec.stats.get('sections', 0)} mục, {rec.stats.get('tables', 0)} bảng")
                        _set(job, rec.rel_path, status="parsed", route=rec.route, detail=what)
                    except Exception as e:                              # noqa: BLE001
                        rec.status, rec.error = "failed", f"{type(e).__name__}: {e}"
                        _set(job, rec.rel_path, status="failed", error=rec.error, stage="parse")
                _tick(st, i, len(todo), f"{i}/{len(todo)}: {rec.rel_path}")
            store.write_inventory(src_dir, records)
            failed = sum(r.status == "failed" for r in todo)
            st.detail = f"{len(todo) - failed}/{len(todo)} thành công" + (f", {failed} lỗi" if failed else "")
            job.result["flow"].update(sql=sum(r.route == "sql" and r.status == "parsed" for r in todo),
                                      doc=sum(r.route == "doc" and r.status == "parsed" for r in todo))
        inventory = json.loads((storage / "inventory.json").read_text(encoding="utf-8"))

        # 7-10 schema (only when some file went to the SQL branch)
        llm = None
        if any(r.route == "sql" and r.status == "parsed" for r in records):
            with _Stage(job, "schema") as st:
                llm = llm_connect(cache=RUNS_DIR / "llm_cache.json") if USE_LLM else None
                if USE_LLM:
                    st.detail = "LLM local đang xem các lần tách bảng (8b)…" if llm else "không gọi được LLM: bỏ qua 8b"
                g = build_schema(storage, llm, describe=False)      # names, descriptions: after the write
                s = g["summary"]
                st.detail = (f"{s['tables']} bảng · {s['relations_confirmed']}/{s['relations']} khoá ngoại khớp trọn vẹn"
                             f" · check {s['checks_passed']}/{s['checks']}")
                if r := s.get("refine"):
                    st.detail += (f" · LLM: {len(r['kept_together'])} cột giữ lại"
                                  f" · luật {r.get('by_rule', 0)}, nhớ {r.get('by_memory', 0)} cặp không phải hỏi")
                    job.result["refine"] = r
                job.result["schema"] = {k: s[k] for k in ("rows_in", "rows_out", "tables", "relations",
                                                          "relations_confirmed", "checks_passed", "checks")}
                job.result["graph"] = _compact_graph(g)
                job.result["graph_rev"] = 1
        else:
            _skip(job, "schema", "không có file dạng bảng")

        # 8b chunk
        with _Stage(job, "chunk") as st:
            chunks = storage_chunks(storage, inventory)
            sheet_text = table_chunks(storage, inventory)
            st.detail = (f"{len(chunks)} chunk từ {len({c.file for c in chunks})} tài liệu"
                         f" · bảng tính: {len(sheet_text)} đoạn để tìm chữ")
            job.result["chunks"] = len(chunks)

        # 9b embed: not built yet
        _skip(job, "embed", "chưa làm: chunk chỉ có index từ khoá, chưa có vector")

        # 10-11 write
        with _Stage(job, "write") as st:
            out = dest_mod.write(cfg, storage, inventory, chunks, lambda m: _say(job, "  " + m), sheet_text)
            job.result["destination"] = out
            st.detail = (f"{out.get('ssot', {}).get('tables', 0)} bảng SSOT · {out['files']} file · "
                         f"{out['chunks']} chunk")

        # 8b, second half: names and descriptions (slow on a CPU), once the schema is in the Destination
        pending = (job.result.get("refine") or {}).get("describe_pending", 0)
        if llm and pending:
            with _Stage(job, "describe") as st:
                _describe(job, st, llm, pending, storage)
                out = dest_mod.write(cfg, storage, inventory, chunks, lambda m: _say(job, "  " + m), sheet_text,
                                     drop=job.result.pop("dropped", ()))
                job.result["destination"] = out
        else:
            _skip(job, "describe", "không bật LLM (SSOT_LLM=1)" if not USE_LLM else
                  "không gọi được LLM" if not llm else "không còn bảng nào cần mô tả")
        job.status = "done"
    except Exception as e:                                              # noqa: BLE001
        job.status, job.error = "failed", f"{type(e).__name__}: {e}"
        _say(job, traceback.format_exc(limit=3).strip().splitlines()[-1])
    finally:
        global _running
        job.finished = time.time()
        for s in job.stages:
            if s["status"] in ("pending", "running"):
                s["status"] = "skipped" if job.status == "failed" else s["status"]
        _say(job, "Xong" if job.status == "done" else f"Dừng: {job.error}")
        _save(job)
        _running = None


def _describe(job: Job, st: _Stage, llm, pending: int, storage: Path) -> None:
    """Build the schema again, now asking the model for names and descriptions; progress per table."""
    before = {t["name"] for t in job.result.get("graph", {}).get("tables", [])}
    ask, done, lock = llm.ask, [0], threading.Lock()

    def counted(system, prompt, schema):
        answer = ask(system, prompt, schema)
        if "answers" not in schema.get("properties", {}):           # a description question
            with lock:                                               # answers come from several threads
                done[0] += 1
                _tick(st, done[0], pending, f"{done[0]}/{pending} bảng")
        return answer

    _tick(st, 0, pending, f"0/{pending} bảng")
    llm.ask = counted
    try:
        g = build_schema(storage, llm, describe=True)
    finally:
        llm.ask = ask
    r = g["summary"].get("refine") or {}
    job.result["refine"] = r
    job.result["graph"] = _compact_graph(g)
    job.result["graph_rev"] = job.result.get("graph_rev", 0) + 1
    job.result["dropped"] = sorted(before - {t["name"] for t in g["tables"]})   # renamed: old names go
    st.detail = (f"{r.get('described_tables', 0)} bảng có mô tả"
                 + (f" · đổi tên: {', '.join(f'{a} → {b}' for a, b in r['renamed'].items())}" if r.get("renamed") else ""))


def _compact_graph(g: dict) -> dict:
    """Only what the page draws: tables (columns, PK, FK) and the foreign keys between them."""
    tables = []
    for t in g["tables"]:
        cols = [[c["name"], c["type"], ("P" if c.get("pk") else "") + ("F" if c.get("fk") else ""), c.get("desc") or ""]
                for c in t["columns"]]
        tables.append({"name": t["name"], "rows": t["rows"], "origin": t["origin"], "pk": t["pk"], "cols": cols,
                       "files": t["files"], "desc": t.get("desc") or ""})
    rels = [{"t": r["table"], "c": r["column"], "rt": r["ref_table"], "rc": r["ref_column"],
             "match": r["row_match"], "enforced": bool(r.get("enforced"))} for r in g["relations"]]
    return {"tables": tables, "relations": rels}


def _skip(job: Job, key: str, why: str) -> None:
    with _lock:
        s = next(s for s in job.stages if s["key"] == key)
        s["status"], s["detail"] = "skipped", why
    _say(job, f"– {s['label']}: {why}")


def start(source_value: str, cfg: dest_mod.DestConfig, label: str | None = None) -> Job:
    global _running
    with _lock:
        if _running:
            raise RuntimeError("Đang có một lượt chạy, chờ nó xong đã")
        job = Job(id=time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4], source=label or source_value,
                  destination=cfg.label(), source_value=source_value)
        _jobs[job.id] = job
        _running = job.id
    threading.Thread(target=_run, args=(job, source_value, cfg), daemon=True, name=f"job-{job.id}").start()
    return job
