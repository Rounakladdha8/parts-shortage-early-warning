"""Tune the early warning on dev seeds 42-46 ONLY (project rules 5b).

    python -m src.evaluate.tune

Tries the default setting and one change at a time, prints EVERY result, then applies the
selection rule written down before any result was seen:
  among settings with total false alarms <= the projection baseline's, fewest line-stop days
  (ties: fewer false alarms, then the simpler setting = earlier in the list).
The winner is saved to src/evaluate/chosen_setting.json and frozen for the held-out test.
"""
import json
from pathlib import Path

import pandas as pd

from src.evaluate.backtest import SeedReplay, score, summarize
from src.generate import config as GC
from src.pipeline.early_warning import DEFAULTS

CHOSEN_FILE = Path(__file__).with_name("chosen_setting.json")
CHOSEN = json.loads(CHOSEN_FILE.read_text()) if CHOSEN_FILE.exists() else dict(DEFAULTS)

# listed in order of simplicity (earlier wins ties); written before running
SETTINGS = {
    "default": {},
    "grace 0 days": {"overdue_grace_days": 0},
    "grace 1 day": {"overdue_grace_days": 1},
    "grace 3 days": {"overdue_grace_days": 3},
    "grace 5 days": {"overdue_grace_days": 5},
    "email +1 day": {"email_buffer_days": 1},
    "email +2 days": {"email_buffer_days": 2},
    "no emails": {"use_emails": False},
    "no count gaps": {"use_count_gaps": False},
    "no usage ratio": {"use_usage_ratio": False},
    "usage ratio >= 1.3": {"usage_ratio_min": 1.3},
    "no note alerts": {"use_note_alerts": False},
}


def main(seeds=tuple(GC.DEV_SEEDS)):
    assert set(seeds) <= set(GC.DEV_SEEDS), "tuning is only allowed on dev seeds 42-46"
    replays = [SeedReplay(s) for s in seeds]
    proj = summarize([score(r, r.alerts("projection")) for r in replays])
    rows = []
    for name, change in SETTINGS.items():
        params = {**DEFAULTS, **change}
        s = summarize([score(r, r.alerts("early", params)) for r in replays])
        rows.append(dict(setting=name, **{k: s[k] for k in ("line_stop_days", "caught", "missed",
                                                             "median_warn_days", "false_alarms", "expedites")}))
        print(rows[-1], flush=True)
    df = pd.DataFrame(rows)
    ok = df[df["false_alarms"] <= proj["false_alarms"]]
    if len(ok):
        pick = ok.sort_values(["line_stop_days", "false_alarms"], kind="stable").iloc[0]
        why = "fewest line-stop days among settings no noisier than the projection baseline"
    else:
        pick = df.sort_values(["false_alarms", "line_stop_days"], kind="stable").iloc[0]
        why = "NO setting was as quiet as the projection baseline; picked the fewest false alarms"
    chosen = {**DEFAULTS, **SETTINGS[pick["setting"]]}
    CHOSEN_FILE.write_text(json.dumps(chosen, indent=2))
    pd.set_option("display.width", 200)
    print(f"\nprojection baseline: line-stop days {proj['line_stop_days']}, false alarms {proj['false_alarms']}")
    print(df.to_string(index=False))
    print(f"\nCHOSEN: '{pick['setting']}' ({why})")


if __name__ == "__main__":
    main()
