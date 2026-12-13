"""The single held-out test on seeds 1001-1020 (project rules 5c). Runs ONCE.

    python -m src.generate.generate --eval      # create the 20 held-out runs
    python -m src.evaluate.final_test           # score them; refuses to run a second time

Methods: no response, basic rule, projection, early warning OFFICIAL ("no emails"),
early warning SECONDARY ("all evidence"). Settings come from the frozen JSON files.
Writes results/final_test_by_seed.csv and results/final_test_summary.csv.
"""
import json
from pathlib import Path

import pandas as pd

from src.evaluate.backtest import SeedReplay, score
from src.generate import config as GC

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "results"
HERE = Path(__file__).parent
METHODS = [
    ("no response", "none", None),
    ("1 basic rule", "basic", None),
    ("2 projection", "projection", None),
    ("3 early warning OFFICIAL (no emails)", "early", json.loads((HERE / "chosen_setting.json").read_text())),
    ("3b early warning SECONDARY (all evidence)", "early", json.loads((HERE / "secondary_setting.json").read_text())),
]


def main():
    by_seed_file = OUT / "final_test_by_seed.csv"
    if by_seed_file.exists():
        raise SystemExit("The held-out test has already been run once. Results are in results/. Not running again.")
    rows = []
    for seed in GC.EVAL_SEEDS:
        rep = SeedReplay(seed)
        for label, method, params in METHODS:
            s = score(rep, rep.alerts(method, params))
            warn = s.pop("warn_days")
            rows.append(dict(method=label, **s, warn_days_median=pd.Series(warn).median() if warn else None,
                             warn_days_list=" ".join(map(str, warn))))
        print(f"seed {seed} done", flush=True)
    df = pd.DataFrame(rows)
    OUT.mkdir(exist_ok=True)
    df.to_csv(by_seed_file, index=False)

    summary = []
    proj = df[df["method"] == "2 projection"].set_index("seed")["line_stop_days"]
    for label, *_ in METHODS:
        g = df[df["method"] == label].set_index("seed")
        warn = [int(w) for x in g["warn_days_list"].dropna() for w in str(x).split() if w]
        diff = g["line_stop_days"] - proj
        summary.append(dict(
            method=label,
            line_stop_days_total=int(g["line_stop_days"].sum()),
            per_seed_mean=round(g["line_stop_days"].mean(), 1), per_seed_sd=round(g["line_stop_days"].std(), 1),
            per_seed_min=int(g["line_stop_days"].min()), per_seed_max=int(g["line_stop_days"].max()),
            events=int(g["events"].sum()), caught=int(g["caught"].sum()), missed=int(g["missed"].sum()),
            median_warn_days=float(pd.Series(warn).median()) if warn else None,
            false_alarms_total=int(g["false_alarms"].sum()),
            false_alarms_per_seed_mean=round(g["false_alarms"].mean(), 1),
            false_alarms_per_seed_sd=round(g["false_alarms"].std(), 1),
            expedites=int(g["expedites"].sum()),
            vs_projection_stop_days_mean=round(diff.mean(), 1),
            seeds_better_than_projection=int((diff < 0).sum()),
            seeds_worse_than_projection=int((diff > 0).sum()),
        ))
    sm = pd.DataFrame(summary)
    sm.to_csv(OUT / "final_test_summary.csv", index=False)
    pd.set_option("display.width", 250, "display.max_columns", 30)
    print(sm.to_string(index=False))


if __name__ == "__main__":
    main()
