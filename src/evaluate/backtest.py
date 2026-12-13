"""Phase 5 backtest: replay every day, compare the three methods with the SAME response to alerts.

    python -m src.evaluate.backtest            # dev seeds 42-46, chosen early-warning setting
    python -m src.evaluate.tune                # tries the listed settings on seeds 42-46

Definitions are fixed in docs/project_rules.md, section 5a. In short:
  * each method gives a set of alerted parts at the end of every day (after the 7-day warm-up)
  * alerts for a part less than 8 days apart form one episode; each episode = one expedite of
    5 days of normal use, arriving 3 days later (same for every method)
  * the simulator is re-run with those expedites; line-stop days are counted there
  * caught / missed / days of warning / false alarms are scored against the answer key events
Evaluation code: may read answers/ and use the simulator. The pipeline never imports this.
"""
import sqlite3
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from src.generate import config as GC
from src.generate.scenarios import all_possible_causes
from src.generate.simulate import simulate
from src.pipeline import clean, extract_text
from src.pipeline.early_warning import Context, basic_alerts, early_warning, projection_alerts
from src.pipeline.export_tableau import as_of_dates
from src.pipeline.risk import risk_as_of

ROOT = Path(__file__).resolve().parents[2]
EPISODE_GAP = 8          # alerts less than 8 days apart = same episode
EXPEDITE_DAYS_OF_USE = 5
EXPEDITE_LEAD = 3
WARN_WINDOW = 14         # an alert 1-14 days before the first stop counts as caught
EVENT_TAIL = 3


def seed_paths(seed: int):
    if seed == GC.DEV_SEED:
        return ROOT / "data" / "raw", ROOT / "answers"
    if seed in GC.DEV_SEEDS:
        return ROOT / "data" / "dev_runs" / f"seed_{seed}" / "raw", ROOT / "answers" / "dev_runs" / f"seed_{seed}"
    return ROOT / "data" / "eval_runs" / f"seed_{seed}" / "raw", ROOT / "answers" / "eval_runs" / f"seed_{seed}"


class SeedReplay:
    """Everything for one seed that does not depend on the early-warning setting (built once)."""
    def __init__(self, seed: int):
        self.seed = seed
        raw, self.answers = seed_paths(seed)
        db = Path(tempfile.mkdtemp()) / "plant.sqlite"
        clean.run(raw, db)
        self.con = sqlite3.connect(db)
        extract_text.run(self.con)
        self.ctx = Context.from_db(self.con)
        self.days = as_of_dates(self.con)                 # rule 4: no alerts in the warm-up week
        self.base = {d: risk_as_of(self.con, d) for d in self.days}
        self.events = pd.read_csv(self.answers / "true_shortage_events.csv")
        self.causes = all_possible_causes(seed)

    def alerts(self, method: str, params: dict | None = None) -> pd.DataFrame:
        rows = []
        for d in self.days:
            b = self.base[d]
            if method == "basic":
                parts = basic_alerts(b)
            elif method == "projection":
                parts = projection_alerts(b)
            elif method == "early":
                ew = early_warning(b, d, self.ctx, params)
                parts = set(ew.loc[ew["alert"], "part_id"])
            else:
                parts = set()
            rows += [(d, p) for p in parts]
        return pd.DataFrame(rows, columns=["day", "part_id"])


def episodes(alerts: pd.DataFrame) -> pd.DataFrame:
    out = []
    for pid, g in alerts.groupby("part_id"):
        prev = None
        for d in sorted(g["day"]):
            dd = date.fromisoformat(d)
            if prev is None or (dd - prev).days >= EPISODE_GAP:
                out.append((pid, d))
            prev = dd
    return pd.DataFrame(out, columns=["part_id", "start"])


def day_index(d: str) -> int:
    return (date.fromisoformat(d) - GC.START_DATE).days


def line_stop_days(rep: SeedReplay, eps: pd.DataFrame) -> int:
    exp = [dict(part_id=r.part_id, day=day_index(r.start) + EXPEDITE_LEAD,
                qty=EXPEDITE_DAYS_OF_USE * GC.daily_usage(r.part_id)) for r in eps.itertuples()]
    w = simulate(rep.seed, rep.causes, {c["scenario_id"] for c in rep.causes}, expedites=exp)
    return len({s["day"] for s in w["stops"]})


def score(rep: SeedReplay, alerts: pd.DataFrame) -> dict:
    eps = episodes(alerts)
    first_alert_day = rep.days[0]
    ev = rep.events[rep.events["first_stop_date"] > first_alert_day]
    caught, warn = 0, []
    for e in ev.itertuples():
        fs = date.fromisoformat(e.first_stop_date)
        lo, hi = (fs - timedelta(days=WARN_WINDOW)).isoformat(), (fs - timedelta(days=1)).isoformat()
        a = alerts[(alerts["part_id"] == e.part_id) & (alerts["day"] >= lo) & (alerts["day"] <= hi)]
        if len(a):
            caught += 1
            warn.append((fs - date.fromisoformat(a["day"].min())).days)
    false_alarms = during = 0
    for r in eps.itertuples():
        pe = rep.events[rep.events["part_id"] == r.part_id]
        s = date.fromisoformat(r.start)
        in_event = any(date.fromisoformat(x.first_stop_date) <= s <=
                       date.fromisoformat(x.last_stop_date) + timedelta(days=EVENT_TAIL) for x in pe.itertuples())
        followed = any(0 < (date.fromisoformat(x.first_stop_date) - s).days <= WARN_WINDOW for x in pe.itertuples())
        if in_event:
            during += 1
        elif not followed:
            false_alarms += 1
    return dict(seed=rep.seed, events=len(ev), caught=caught, missed=len(ev) - caught,
                warn_days=warn, false_alarms=false_alarms, alerts_during_stop=during,
                expedites=len(eps), line_stop_days=line_stop_days(rep, eps))


def summarize(rows: list[dict]) -> dict:
    warn = [w for r in rows for w in r["warn_days"]]
    return dict(line_stop_days=sum(r["line_stop_days"] for r in rows), events=sum(r["events"] for r in rows),
                caught=sum(r["caught"] for r in rows), missed=sum(r["missed"] for r in rows),
                median_warn_days=float(pd.Series(warn).median()) if warn else None,
                false_alarms=sum(r["false_alarms"] for r in rows),
                alerts_during_stop=sum(r["alerts_during_stop"] for r in rows),
                expedites=sum(r["expedites"] for r in rows))


def compare(replays: list[SeedReplay], early_params: dict | None = None) -> pd.DataFrame:
    table = {}
    for method in ("none", "basic", "projection", "early"):
        rows = [score(rep, rep.alerts(method, early_params)) for rep in replays]
        table[method] = summarize(rows)
        table[method]["per_seed_stop_days"] = [r["line_stop_days"] for r in rows]
    return pd.DataFrame(table).T


def main(seeds=tuple(GC.DEV_SEEDS)):
    from src.evaluate.tune import CHOSEN
    replays = [SeedReplay(s) for s in seeds]
    pd.set_option("display.width", 220)
    print(compare(replays, CHOSEN).to_string())


if __name__ == "__main__":
    main()
