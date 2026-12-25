"""Step 8b (schema/refine.py) with a stand-in for the model: no Ollama needed."""
import json

from ssot.schema.normalize import normalize
from ssot.schema.refine import Refiner
from tests.test_schema import _lines


class FakeModel:
    """Says 'chance' for the Ys in `chance`, names tables from `names`."""
    model, asked, cached, seconds = "fake", 0, 0, 0.0

    def __init__(self, chance=(), names=None):
        self.chance, self.names, self.questions = set(chance), names or {}, []

    def ask(self, system, prompt, schema):
        self.asked += 1
        self.questions.append(prompt)
        if "answers" in schema["properties"]:
            ys = [line.split("'")[1] for line in prompt.splitlines() if line.startswith("Y = ")]
            return {"answers": [{"y": y, "verdict": "chance" if y in self.chance else "design", "why": "test"}
                                for y in ys]}
        table = prompt.split("'")[1]
        return {"name": self.names.get(table, table), "description": f"bảng {table}",
                "columns": [{"column": "Khách", "description": "tên khách"}]}


def test_split_by_chance_stays_and_is_remembered(tmp_path):
    model = FakeModel(chance={"Mã KH"})
    r = Refiner(tmp_path, model)
    tables = {t.name: t for t in normalize([_lines()], r.judge_split)}
    assert "Mã KH" in tables["ban_hang"].df.columns            # kept with the lines, not moved to 'don'
    assert r.kept and r.kept[0]["y"] == "Mã KH"
    r.save()
    saved = json.loads((tmp_path / "overrides.json").read_text())
    assert saved["splits"]["ban_hang|Mã đơn|Mã KH"]["verdict"] == "chance"
    # next run without a model: the same schema from overrides.json
    again = {t.name: list(t.df.columns) for t in normalize([_lines()], Refiner(tmp_path, None).judge_split)}
    assert again == {n: list(t.df.columns) for n, t in tables.items()}


def test_no_model_no_overrides_changes_nothing(tmp_path):
    plain = {t.name: list(t.df.columns) for t in normalize([_lines()])}
    judged = {t.name: list(t.df.columns) for t in normalize([_lines()], Refiner(tmp_path, None).judge_split)}
    assert plain == judged and not (tmp_path / "overrides.json").exists()


def test_user_decision_wins_over_the_model(tmp_path):
    (tmp_path / "overrides.json").write_text(json.dumps(
        {"splits": {"ban_hang|Mã đơn|Mã KH": {"verdict": "design", "source": "user"}}, "tables": {}}))
    tables = {t.name: t for t in normalize([_lines()], Refiner(tmp_path, FakeModel(chance={"Mã KH"})).judge_split)}
    assert "Mã KH" not in tables["ban_hang"].df.columns


def test_rename_follows_parents_edges_and_descriptions(tmp_path):
    from ssot.schema.relations import detect_relations
    tables = normalize([_lines()])
    edges = detect_relations(tables)
    r = Refiner(tmp_path, FakeModel(names={"kh": "customer", "don": "Đơn hàng!", "hang": "ban_hang"}))
    cols, tabs = r.name_and_describe(tables, edges, None, {}, {})
    names = {t.name for t in tables}
    assert "customer" in names and "kh" not in names
    assert "don" in names                                      # 'đơn_hàng' is not ascii: kept
    assert "hang" in names                                     # 'ban_hang' is taken: kept
    assert ("don", "customer") in {(e.table, e.ref_table) for e in edges}
    assert tabs["customer"] == "bảng kh" and cols["customer.Khách"] == "tên khách"
    assert all(t.parent != "kh" for t in tables)


def test_name_rules_settle_only_the_sure_cases():
    from ssot.schema.refine import split_rule
    assert split_rule("Mã SP", "Tên sản phẩm")[0] == "design"
    assert split_rule("Mã hàng", "ĐVT")[0] == "design"
    assert split_rule("Material", "UOM")[0] == "design"
    for x, y in [("Mã SP", "Tên KH"), ("Số phiếu", "ĐVT"), ("Customer", "SKU"), ("MO", "Factory")]:
        assert split_rule(x, y) is None


def test_memory_answers_the_same_names_in_another_business(tmp_path, monkeypatch):
    monkeypatch.setenv("SSOT_SPLIT_MEMORY", str(tmp_path / "memory.json"))
    first = Refiner(tmp_path / "a", FakeModel(chance={"Mã KH"}))
    (tmp_path / "a").mkdir()
    normalize([_lines()], first.judge_split)
    first.save()
    model = FakeModel()                                   # would say design: the memory says chance
    second = Refiner(tmp_path / "b", model)
    tables = {t.name: t for t in normalize([_lines()], second.judge_split)}
    assert "Mã KH" in tables["ban_hang"].df.columns and second.by_memory >= 1
    assert second.by_rule >= 1                            # Mã hàng -> Tên hàng: no question


def test_descriptions_found_when_the_model_writes_columns_in_snake_case(tmp_path):
    class Snake(FakeModel):
        def ask(self, system, prompt, schema):
            if "answers" in schema["properties"]:
                return super().ask(system, prompt, schema)
            return {"name": "ban_hang", "description": "dòng bán", "columns": [{"column": "ma_don", "description": "mã đơn"},
                                                                               {"column": "Không có", "description": "x"}]}
    from ssot.schema.relations import detect_relations
    tables = normalize([_lines()])
    r = Refiner(tmp_path, Snake())
    cols, _ = r.name_and_describe(tables, detect_relations(tables), None, {}, {})
    assert cols.get("ban_hang.Mã đơn") == "mã đơn" and not any(k.endswith("Không có") for k in cols)
