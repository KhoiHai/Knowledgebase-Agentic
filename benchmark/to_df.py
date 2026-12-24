import sys, json
sys.path.insert(0, sys.argv[1])
sys.stdout.reconfigure(encoding="utf-8")
import pandas as pd
from parsing import parse_file

def tables_to_dfs(d):
    out = {}
    for tid, t in d["tables"].items():
        ncol = max((len(r) for r in t["header"] + t["rows"]), default=0)
        cols = t["labels"] or (t["header"][-1] if t["header"] else [f"col_{i}" for i in range(ncol)])
        cols = [c or f"col_{i}" for i, c in enumerate(cols)]
        rows = [r + [""] * (ncol - len(r)) for r in t["rows"]]
        df = pd.DataFrame(rows, columns=cols[:ncol])
        df = df.apply(lambda s: pd.to_numeric(s.str.replace("%", "", regex=False), errors="ignore") if s.dtype == object else s)
        # sheet name for xlsx
        page = t["source"][0]["page"]
        sheet = next((p.get("name") for p in d["pages"] if p["number"] == page), None)
        out[tid] = (sheet, t["caption"], df)
    return out

for f in sys.argv[2:]:
    d = parse_file(f)
    print("#####", f)
    for tid, (sheet, cap, df) in tables_to_dfs(d).items():
        print(f"--- {tid} sheet={sheet} caption={cap} shape={df.shape}")
        print(df.head(4).to_string()); print(df.dtypes.to_dict())
