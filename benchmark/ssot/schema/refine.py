"""Step 8b, Schema Refinement: what the data cannot tell, asked to a local language model (ssot/llm.py),
written down in storage/<business>/overrides.json for the user to review.

1. Splits by chance. Step 8a moves Y to a table of X when every X has one Y in the data. That is the
   design for an order and its date, chance for a customer who happened to buy one product (12
   customers, 12 SKUs): the model tells which (evaluated on 163 splits of 21 datasets: every chance
   found, 3 of 154 designs called chance). Only ever "do not split": a wrong answer keeps a column
   in its table, it never loses or invents data.
2. Table names: bom_bom -> bom_header; snake_case, unique, else the old name stays.
3. Descriptions of tables and columns (Vietnamese): COMMENT ON in the database and catalog.json,
   for the people and the agents who query it. A description from the customer's own files (the
   glossary, describe.py) wins over the model's.

overrides.json holds every decision with its reason and source ("llm" or "user"). It is read on each
run, with or without the model: a decision taken once gives the same schema the next time, and a
decision of the user is never replaced. Without a model and without overrides, nothing changes.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

import pandas as pd

from ..llm import Client, LLMError
from ..textnorm import fold
from .model import Table
from .relations import Edge

OVERRIDES = "overrides.json"
MEMORY = "split_memory.json"          # decisions by column names, shared by every business (next to the LLM cache)

SPLIT_SYSTEM = """You review a database schema built automatically from business files (sales, purchases, production).
In one table, every value of column X always comes with a single value of each column Y.
Decide, for each Y, whether that is BY DESIGN (Y is a property of the thing X identifies, it can only have
one value: an order has one date and one customer, a product has one name and unit, a machine stands in one
factory) or BY CHANCE (it happens in this data but the business allows several: a customer may buy other
products, a product may come from several suppliers or be made in several factories, an inspector belongs to
the inspection, not to the production order).
Empty values do not matter: a sale to a walk-in customer has no customer code, it still never has two.
The only question is: can ONE value of X have SEVERAL DIFFERENT values of Y in this business?
Answer only JSON."""

SPLIT_SCHEMA = {
    "type": "object",
    "properties": {"answers": {"type": "array", "items": {
        "type": "object",
        "properties": {"y": {"type": "string"}, "verdict": {"type": "string", "enum": ["design", "chance"]},
                       "why": {"type": "string"}},
        "required": ["y", "verdict", "why"]}}},
    "required": ["answers"],
}

DESCRIBE_SYSTEM = """Bạn mô tả một bảng của cơ sở dữ liệu được dựng tự động từ file của một doanh nghiệp
(bán hàng, mua hàng, kho, sản xuất...). Viết tiếng Việt, ngắn gọn, chỉ những gì tên cột và giá trị cho thấy;
không bịa thông tin không có.
- name: tên bảng dạng snake_case không dấu, ngắn, nói đúng mỗi dòng của bảng là gì. Giữ tên hiện tại nếu nó
  đã rõ nghĩa. Dùng cùng ngôn ngữ với tên cột (cột tiếng Anh thì tên tiếng Anh).
- description: một câu, tối đa 15 từ: mỗi dòng của bảng là gì.
- columns: một mục cho MỖI cột trong danh sách, không bỏ cột nào; mỗi cột tối đa 10 từ; cột trạng thái hay
  mã loại thì nêu các giá trị.
Chỉ trả lời JSON."""

DESCRIBE_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "description": {"type": "string"},
        "columns": {"type": "array", "items": {
            "type": "object",
            "properties": {"column": {"type": "string"}, "description": {"type": "string"}},
            "required": ["column", "description"]}},
    },
    "required": ["name", "description", "columns"],
}

_NAME = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_EMPTY = ("nan", "None", "<NA>", "NaT", "")
SAMPLES = 3


# ---------------------------------------------------------------- split rules: the sure cases, no model
_CODE_WORDS = {"ma", "id", "code", "no", "number", "so"}
_NAME_WORDS = {"ten", "name"}
_UNITS = {"dvt", "uom", "unit", "don vi", "don vi tinh"}
_ITEMS = {"sp", "san pham", "hang", "hang hoa", "mat hang", "hh", "item", "material", "sku", "product",
          "vat tu", "nvl", "nguyen lieu", "nguyen vat lieu"}


def _words(c: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(c))


def _same(a: list[str], b: list[str]) -> bool:
    """'san pham' and 'sp' name the same thing: equal words or one is the initials of the other."""
    ja, jb = " ".join(a), " ".join(b)
    return ja == jb or "".join(w[0] for w in a) == jb.replace(" ", "") or "".join(w[0] for w in b) == ja.replace(" ", "")


def split_rule(x: str, y: str) -> tuple[str, str] | None:
    """(verdict, why) when the column names alone settle it, else None (the model is asked).
    By design: Y is the name of what X codes (Mã SP -> Tên SP, Customer -> Customer Name), or Y is the
    unit of an item (Mã hàng -> ĐVT, Material -> UOM). Never "chance": that needs the meaning."""
    wx, wy = _words(x), _words(y)
    if not wx or not wy:
        return None
    ex = [w for w in wx if w not in _CODE_WORDS] or wx
    if wy[0] in _NAME_WORDS or wy[-1] in _NAME_WORDS:
        ey = [w for w in wy if w not in _NAME_WORDS]
        if not ey or _same(ex, ey):
            return "design", f"rule: '{y}' is the name of the '{x}'"
    if " ".join(wy) in _UNITS and " ".join(ex) in _ITEMS:
        return "design", f"rule: an item '{x}' has one unit '{y}'"
    return None


def _col_key(c: str) -> str:
    """'Số HĐ', 'so_hd', 'So HD' -> 'so_hd': a column named by the model as it would name a table."""
    return "_".join(_words(str(c)))


def memory_key(x: str, y: str) -> str:
    return f"{' '.join(_words(x))}|{' '.join(_words(y))}"


def split_question(t: Table, x: str, deps: list[str]) -> str:
    rows = t.df[t.df[x].notna()]
    sample = rows[[x] + deps].drop_duplicates(x).head(4).astype(str).values.tolist()
    lines = [f"Table '{t.name}' with columns: {', '.join(c for c in t.df.columns if c != '_source')}",
             f"{len(rows)} rows, {rows[x].nunique()} distinct values of X.",
             f"X = '{x}'"]
    for k, y in enumerate(deps):
        filled = [(s[0], s[1 + k]) for s in sample if str(s[1 + k]) not in _EMPTY]
        pairs = "; ".join(f"{a} -> {b}" for a, b in filled[:4]) or "(mostly empty)"
        lines.append(f"Y = '{y}'   examples (X -> Y): {pairs}")
    return "\n".join(lines)


def _values(s: pd.Series) -> str:
    vals = [str(v) for v in s.dropna().drop_duplicates().head(SAMPLES)]
    return ", ".join(v if len(v) <= 40 else v[:39] + "…" for v in vals)


def describe_question(t: Table, edges: list[Edge], tables: dict[str, Table], glossary_notes: list[str]) -> str:
    origin = {"file": "từ một file", "union": f"gộp từ {len(t.sources)} file",
              "split": f"tách từ bảng '{t.parent}'", "merge": f"tách từ bảng '{t.parent}' rồi gộp với danh mục"}
    files = ", ".join(t.sources[:3]) + (f" … ({len(t.sources)} file)" if len(t.sources) > 3 else "")
    out_fk = {e.column: e for e in edges if e.table == t.name}
    lines = [f"Bảng hiện tên '{t.name}' ({origin.get(t.origin, t.origin)}); file nguồn: {files}",
             f"{t.rows} dòng. Khoá chính: {', '.join(t.pk) or '(không có)'}.", "Cột:"]
    for c in t.df.columns:
        if c.startswith("_") and c != "_path_folder":
            continue
        role = []
        if c in t.pk:
            role.append("khoá chính")
        if c in out_fk:
            role.append(f"→ {out_fk[c].ref_table}.{out_fk[c].ref_column}")
        lines.append(f"- {c} ({t.kinds[c]}{', ' + ', '.join(role) if role else ''}) vd: {_values(t.df[c])}")
    incoming = [f"{e.table}.{e.column}" for e in edges if e.ref_table == t.name]
    if incoming:
        lines.append(f"Các bảng trỏ tới bảng này: {', '.join(incoming[:8])}")
    if glossary_notes:
        lines.append("Ghi chú trong tài liệu của khách: " + " / ".join(glossary_notes[:6]))
    return "\n".join(lines)


class Refiner:
    def __init__(self, storage: Path, client: Client | None, describe: bool = True):
        """describe=False: no new question for names and descriptions (only cached answers): the schema
        comes fast, the descriptions are asked later by a second build with describe=True."""
        self.path = Path(storage) / OVERRIDES
        self.client = client
        self.describe = describe
        self.describe_pending = 0           # tables left without a description because describe=False
        self.data = {"splits": {}, "tables": {}}
        if self.path.exists():
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
        self.errors: list[str] = []
        self.kept: list[dict] = []          # splits undone in this run
        self.renamed: dict[str, str] = {}
        self.by_rule = self.by_memory = 0   # split answers that cost no question
        self.lock = threading.Lock()        # judge_split may run for several tables at once
        self.memory_path = (Path(os.environ["SSOT_SPLIT_MEMORY"]) if os.environ.get("SSOT_SPLIT_MEMORY")
                            else client.cache_path.parent / MEMORY if getattr(client, "cache_path", None) else None)
        self.memory: dict[str, dict] = {}   # read once: a run does not depend on the order of its own answers
        if self.memory_path and self.memory_path.exists():
            self.memory = json.loads(self.memory_path.read_text(encoding="utf-8"))

    # ---------------------------------------------------------------- 1. splits
    def judge_split(self, t: Table, x: str, deps: list[str]) -> list[str]:
        """The Ys that really belong to X (to be moved); the others stay in t.
        Who decides, first to last: the user (overrides.json), the name rules, an earlier answer of the
        model for this table, the memory (same column names in another table or business), the model."""
        keys = {y: f"{t.name}|{x}|{y}" for y in deps}
        splits = self.data["splits"]
        with self.lock:
            for y in deps:
                d = splits.get(keys[y])
                if d and d.get("source") == "user":
                    continue
                if r := split_rule(x, y):
                    splits[keys[y]] = {"verdict": r[0], "why": r[1], "source": "rule"}
                    self.by_rule += 1
                elif not d and (m := self.memory.get(memory_key(x, y))) and m.get("verdict"):
                    splits[keys[y]] = {"verdict": m["verdict"], "why": m.get("why", ""), "source": "memory"}
                    self.by_memory += 1
            missing = [y for y in deps if keys[y] not in splits]
        if missing and self.client:
            try:
                answer = self.client.ask(SPLIT_SYSTEM, split_question(t, x, missing), SPLIT_SCHEMA)
                said = {a.get("y"): a for a in answer.get("answers", [])}
                with self.lock:
                    for y in missing:
                        if keys[y] not in splits and y in said:
                            splits[keys[y]] = {"verdict": said[y].get("verdict", "design"),
                                               "why": said[y].get("why", ""), "source": "llm"}
            except LLMError as e:
                with self.lock:
                    self.errors.append(f"split {t.name}.{x}: {e}")
        move = []
        for y in deps:
            d = splits.get(keys[y])
            if d and d.get("verdict") == "chance":
                with self.lock:
                    self.kept.append({"table": t.name, "x": x, "y": y, "why": d.get("why", ""),
                                      "source": d.get("source")})
                t.notes.append(f"'{y}' kept: one '{x}' may have several ({d.get('source')}: {d.get('why', '')})")
            else:
                move.append(y)
        return move

    # ---------------------------------------------------------------- 2-3. names, descriptions
    def name_and_describe(self, tables: list[Table], edges: list[Edge], glossary,
                          col_desc: dict, tab_desc: dict) -> tuple[dict, dict]:
        by_name = {t.name: t for t in tables}
        notes = list(getattr(glossary, "notes", []) or []) if glossary else []
        asks: dict[str, str] = {}
        for t in tables:
            question = describe_question(t, edges, by_name, notes) \
                if self.data["tables"].get(t.name) is None and self.client else None
            if question and not self.describe and not self.client.has(DESCRIBE_SYSTEM, question):
                self.describe_pending += 1
                question = None
            if question:
                asks[t.name] = question
        answers = self._ask_all(asks)                    # several tables at once (SSOT_LLM_PARALLEL)
        for t in tables:
            d = self.data["tables"].get(t.name)
            if t.name in answers:
                a = answers[t.name]
                real = {_col_key(c): c for c in t.df.columns}       # the model writes 'Số HĐ' as 'so_hd'
                d = {"name": a.get("name", t.name), "description": a.get("description", ""),
                     "columns": {real[_col_key(c["column"])]: c["description"] for c in a.get("columns", [])
                                 if _col_key(c.get("column", "")) in real and c.get("description")},
                     "source": "llm"}
                self.data["tables"][t.name] = d
            if not d:
                continue
            if d.get("description") and t.name not in tab_desc:
                tab_desc[t.name] = d["description"]
            for c, text in (d.get("columns") or {}).items():
                if c in t.df.columns and c not in col_desc:          # the customer's glossary first
                    col_desc[f"{t.name}.{c}"] = text
        self._rename(tables, edges, col_desc, tab_desc)
        return col_desc, tab_desc

    def _ask_all(self, asks: dict[str, str]) -> dict[str, dict]:
        """Description answers by table, asked `client.parallel` at a time; a failed one is left out."""
        def one(item):
            name, question = item
            try:
                return name, self.client.ask(DESCRIBE_SYSTEM, question, DESCRIBE_SCHEMA)
            except LLMError as e:
                with self.lock:
                    self.errors.append(f"describe {name}: {e}")
                return name, None
        workers = max(1, getattr(self.client, "parallel", 1))
        if workers > 1 and len(asks) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(workers) as pool:
                done = list(pool.map(one, asks.items()))
        else:
            done = [one(i) for i in asks.items()]
        return {n: a for n, a in done if a is not None}

    def _rename(self, tables: list[Table], edges: list[Edge], col_desc: dict, tab_desc: dict) -> None:
        taken = {t.name for t in tables}
        plan = {}
        for t in tables:
            new = (self.data["tables"].get(t.name) or {}).get("name", t.name)
            new = re.sub(r"[\s\-]+", "_", str(new).strip().lower())     # anything else: not a name, kept
            if new != t.name and _NAME.match(new) and new not in taken:
                plan[t.name] = new
                taken.add(new)
        for t in tables:
            if t.parent in plan:
                t.parent = plan[t.parent]
            if t.name in plan:
                t.notes.append(f"renamed from '{t.name}' ({self.data['tables'][t.name].get('source')})")
                t.name = plan[t.name]
        for e in edges:
            e.table, e.ref_table = plan.get(e.table, e.table), plan.get(e.ref_table, e.ref_table)
        for old, new in plan.items():
            if old in tab_desc:
                tab_desc[new] = tab_desc.pop(old)
            for k in [k for k in col_desc if k.startswith(old + ".")]:
                col_desc[new + k[len(old):]] = col_desc.pop(k)
        self.renamed = plan

    # ---------------------------------------------------------------- record
    def save(self) -> None:
        if self.data["splits"] or self.data["tables"]:
            self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        self._remember()

    def _remember(self) -> None:
        """The answers of the model and of the user, by column names, for the next tables and businesses.
        Names answered both ways (one table design, another chance) are not remembered: the model decides."""
        if not self.memory_path:
            return
        mem = json.loads(self.memory_path.read_text(encoding="utf-8")) if self.memory_path.exists() else {}
        changed = False
        for key, d in self.data["splits"].items():
            if d.get("source") not in ("llm", "user") or key.count("|") < 2:
                continue
            _, x, y = key.split("|", 2)
            k, new = memory_key(x, y), {"verdict": d["verdict"], "why": d.get("why", ""), "source": d["source"]}
            old = mem.get(k)
            if old == new or (old and old.get("source") == "user" and new["source"] == "llm"):
                continue
            if old and old.get("verdict") != new["verdict"] and old.get("source") == new["source"] == "llm":
                new = {"verdict": None, "why": "answered both ways", "source": "llm"}
            mem[k], changed = new, True
        if changed:
            self.memory_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.memory_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(mem, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
            tmp.replace(self.memory_path)

    def summary(self) -> dict:
        c = self.client
        return {"model": c.model if c else None, "asked": c.asked if c else 0, "cached": c.cached if c else 0,
                "seconds": round(c.seconds, 1) if c else 0, "by_rule": self.by_rule, "by_memory": self.by_memory,
                "kept_together": sorted(self.kept, key=lambda k: (k["table"], k["x"], k["y"])), "renamed": self.renamed,
                "described_tables": sum(bool((d or {}).get("description")) for d in self.data["tables"].values()),
                "describe_pending": self.describe_pending, "errors": self.errors, "overrides": OVERRIDES}
