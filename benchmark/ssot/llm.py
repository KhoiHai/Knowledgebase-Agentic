"""A local language model (Ollama) for the decisions the rules cannot take: what the data means.

    client = connect()                 # None when no model is reachable: the pipeline runs without it
    answer = client.ask(system, prompt, schema)

Configuration (environment):
    SSOT_LLM_URL     where Ollama listens         default http://127.0.0.1:11434
    SSOT_LLM_MODEL   the model                    default qwen3.5:4b
    SSOT_LLM_PARALLEL questions asked at once     default 4 (Ollama answers that many at the same time with
                                                  OLLAMA_NUM_PARALLEL=4; with fewer slots the others wait their turn)

Only schema facts go to the model (table and column names, a few sample values); it runs on this
machine or the company's network, nothing leaves it. Answers are JSON constrained by a schema,
temperature 0, no "thinking" (minutes per answer on a CPU); each answer is cached on disk by the
hash of (model, question), so a second run asks nothing and gives the same schema.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = os.environ.get("SSOT_LLM_URL", "http://127.0.0.1:11434").rstrip("/")
MODEL = os.environ.get("SSOT_LLM_MODEL", "qwen3.5:4b")
TIMEOUT = 900
KEEP_ALIVE = os.environ.get("SSOT_LLM_KEEP_ALIVE", "30m")   # the model stays in memory between runs
PARALLEL = max(1, int(os.environ.get("SSOT_LLM_PARALLEL", "4") or 1))


class LLMError(RuntimeError):
    pass


class Client:
    def __init__(self, url: str = URL, model: str = MODEL, cache: Path | None = None):
        self.url, self.model, self.cache_path = url, model, cache
        self.cache: dict[str, dict] = {}
        if cache and cache.exists():
            self.cache = json.loads(cache.read_text(encoding="utf-8"))
        self.asked = self.cached = 0
        self.seconds = 0.0
        self.parallel = PARALLEL
        self.lock = threading.Lock()        # ask() may be called from several threads

    def key(self, system: str, prompt: str) -> str:
        return hashlib.sha256(f"{self.model}\n{system}\n{prompt}".encode()).hexdigest()

    def has(self, system: str, prompt: str) -> bool:
        """The answer is in the cache: asking costs nothing."""
        return self.key(system, prompt) in self.cache

    def ask(self, system: str, prompt: str, schema: dict) -> dict:
        k = self.key(system, prompt)
        with self.lock:
            if k in self.cache:
                self.cached += 1
                return self.cache[k]
        body = {"model": self.model, "stream": False, "think": False, "format": schema, "keep_alive": KEEP_ALIVE,
                "options": {"temperature": 0, "num_ctx": 8192},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        req = urllib.request.Request(f"{self.url}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                out = json.loads(r.read())
            answer = json.loads(out["message"]["content"])
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError) as e:
            raise LLMError(f"{type(e).__name__}: {e}") from e
        with self.lock:
            self.seconds += time.perf_counter() - t0
            self.asked += 1
            self.cache[k] = answer
            self.save()
        return answer

    def save(self) -> None:
        if self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.cache, ensure_ascii=False, indent=0), encoding="utf-8")
            tmp.replace(self.cache_path)


def connect(cache: Path | None = None, url: str = URL, model: str = MODEL) -> Client | None:
    """A client when Ollama answers and has the model, else None."""
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=3) as r:
            names = {m["name"] for m in json.loads(r.read()).get("models", [])}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    if model not in names and f"{model}:latest" not in names:
        return None
    return Client(url, model, cache)
