"""Everything the app shows, as plain functions (no Streamlit here, so it can be tested).

Data sources (project rule 3):
  * data/raw/ -> cleaned into data/clean/plant.sqlite by the Phase 2 pipeline, text signals by Phase 4
  * reference/part_aliases.csv (through the pipeline's part finder)
  * the two FROZEN early-warning settings in src/evaluate/ (chosen_setting.json, secondary_setting.json)
  * results/final_test_*.csv: the published held-out scores (aggregate numbers only, run once)
Every view is computed "as of" a day, with only what was known by the end of that day (rule 4).
The warning rules themselves live in src/pipeline/early_warning.py and are not changed here.
"""
import json
import re
import sqlite3
import threading
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from src.pipeline import clean, extract_text
from src.pipeline.early_warning import Context, basic_alerts, early_warning, projection_alerts
from src.pipeline.export_tableau import as_of_dates
from src.pipeline.risk import risk_as_of

ROOT = Path(__file__).resolve().parents[1]
SETTINGS_DIR = ROOT / "src" / "evaluate"
RESULTS_DIR = ROOT / "results"

VERSIONS = {
    "official": dict(file="chosen_setting.json",
                     label="Official: early warning without supplier emails",
                     short="official (no emails)"),
    "secondary": dict(file="secondary_setting.json",
                      label="Secondary view: early warning with all evidence (incl. supplier emails)",
                      short="secondary (all evidence)"),
}
SIMULATED_NOTE = ("All data in this app is **simulated**: a made-up battery pack line, fictional suppliers "
                  "and generated emails and notes. It is not real plant data.")


def load_setting(version: str) -> dict:
    return json.loads((SETTINGS_DIR / VERSIONS[version]["file"]).read_text(encoding="utf-8"))


def ensure_db(db_path: Path = clean.DB_PATH, raw_dir: Path = clean.RAW_DIR) -> Path:
    """Build the database from data/raw if it is missing or has no text signals yet."""
    ok = False
    if Path(db_path).exists():
        con = sqlite3.connect(db_path)
        tables = {t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.close()
        ok = {"email_signals", "note_signals"} <= tables
    if not ok:
        clean.run(raw_dir, db_path)
        con = sqlite3.connect(db_path)
        extract_text.run(con)
        con.close()
    return Path(db_path)


class Plant:
    """One cleaned database plus cached per-day results. Thread-safe for Streamlit sessions."""

    def __init__(self, db_path: Path):
        self.con = sqlite3.connect(db_path, check_same_thread=False)
        self.lock = threading.Lock()
        self.ctx = Context.from_db(self.con)
        self.days = as_of_dates(self.con)
        self.parts = pd.read_sql("SELECT p.part_id, p.name AS part_name, s.name AS supplier, p.lead_time_days, "
                                 "p.single_source FROM parts p LEFT JOIN suppliers s USING (supplier_id)", self.con)
        self.finder = extract_text.PartFinder(self.con)
        self.settings = {v: load_setting(v) for v in VERSIONS}
        self._base, self._early, self._corrected = {}, {}, {}

    # ---------------------------------------------------------------- core, cached per day
    def base(self, asof: str) -> dict:
        if asof not in self._base:
            with self.lock:                      # risk_as_of uses temp tables on the shared connection
                self._base[asof] = risk_as_of(self.con, asof)
        return self._base[asof]

    def early(self, asof: str, version: str) -> pd.DataFrame:
        key = (asof, version)
        if key not in self._early:
            self._early[key], self._corrected[key] = early_warning(
                self.base(asof), asof, self.ctx, self.settings[version], with_projection=True)
        return self._early[key]

    def corrected_projection(self, asof: str, version: str) -> pd.DataFrame:
        """The 7-day projection after evidence corrections: what the early warning used (display only)."""
        self.early(asof, version)
        return self._corrected[(asof, version)]

    # ---------------------------------------------------------------- page 1: parts at risk
    def at_risk(self, asof: str, version: str) -> pd.DataFrame:
        """One row per part, flagged parts first. 'early_warning' is the chosen version's alert."""
        b = self.base(asof)
        r = b["risk"]
        ew = self.early(asof, version)
        basic, proj = basic_alerts(b), projection_alerts(b)
        df = (self.parts[["part_id", "part_name", "supplier"]]
              .merge(r[["part_id", "stock_now", "safety_stock", "avg_daily_demand", "days_of_supply", "risk"]],
                     on="part_id")
              .merge(ew[["part_id", "alert", "first_short_day", "min_balance_7d", "evidence"]], on="part_id"))
        df["early_warning"] = df.pop("alert").astype(bool)
        df["reasons"] = df.pop("evidence").map(len)
        df["projection_rule"] = df["part_id"].isin(proj)
        df["basic_rule"] = df["part_id"].isin(basic)
        df = df.rename(columns={"avg_daily_demand": "avg_daily_use", "risk": "projection_risk",
                                "first_short_day": "first_short_date", "min_balance_7d": "lowest_stock_7d"})
        df = df.merge(next_delivery(b["open_orders"]), on="part_id", how="left")
        df.insert(0, "as_of_date", asof)
        df["days_to_short"] = [(date.fromisoformat(d) - date.fromisoformat(asof)).days if isinstance(d, str)
                               else None for d in df["first_short_date"]]
        return df.sort_values(["early_warning", "first_short_date", "days_of_supply"],
                              ascending=[False, True, True], na_position="last").reset_index(drop=True)

    # ---------------------------------------------------------------- page 2: why is this flagged?
    def why(self, asof: str, part_id: str, version: str, lookback_days: int = 21) -> dict:
        b = self.base(asof)
        row = self.at_risk(asof, version).set_index("part_id").loc[part_id]
        ew = self.early(asof, version).set_index("part_id").loc[part_id]
        lo = (date.fromisoformat(asof) - timedelta(days=lookback_days)).isoformat()
        con = self.con
        orders = b["open_orders"][b["open_orders"]["part_id"] == part_id].drop(columns=["part_id"])
        with self.lock:
            counts = pd.read_sql("SELECT count_date, location, system_qty, counted_qty, "
                                 "counted_qty - system_qty AS gap FROM cycle_counts "
                                 "WHERE part_id = ? AND count_date BETWEEN ? AND ? ORDER BY count_date DESC",
                                 con, params=(part_id, lo, asof))
            emails = pd.read_sql("SELECT s.message_id, s.sent_date, s.kind, s.po_id, s.new_date, s.cause_text, "
                                 "e.subject, e.body FROM email_signals s JOIN emails e USING (message_id) "
                                 "WHERE s.part_id = ? AND s.sent_date BETWEEN ? AND ? ORDER BY s.sent_date DESC",
                                 con, params=(part_id, lo, asof))
            notes = pd.read_sql("SELECT DISTINCT n.note_id, n.note_date, n.shift, s.kind, n.text "
                                "FROM note_signals s JOIN shift_notes n USING (note_id) "
                                "WHERE s.part_id = ? AND n.note_date BETWEEN ? AND ? ORDER BY n.note_date DESC",
                                con, params=(part_id, lo, asof))
        proj = b["projection"][b["projection"]["part_id"] == part_id][
            ["day", "days_ahead", "demand", "receipts", "projected_end", "safety_stock"]]
        corrected = self.corrected_projection(asof, version)
        corrected = corrected[corrected["part_id"] == part_id].drop(columns=["part_id"])
        return dict(row=row, evidence=list(ew["evidence"]), alert=bool(ew["alert"]), orders=orders,
                    corrected=corrected,
                    counts=counts, emails=emails, notes=notes, projection=proj,
                    emails_used=bool(self.settings[version]["use_emails"]))

    # ---------------------------------------------------------------- page 3: question box
    def find_part(self, text: str):
        m = re.search(r"\bP\s*-?\s*0*(\d{1,3})\b", text, re.I)
        if m:
            pid = f"P{int(m.group(1)):03d}"
            if pid in set(self.parts["part_id"]):
                return pid
        pid, _ = self.finder.find(text)
        return pid


def next_delivery(open_orders: pd.DataFrame) -> pd.DataFrame:
    """Display only: each part's earliest expected delivery among orders open at the as-of date,
    and the quantity of all open orders expected that day. Uses expected_date from open_orders.sql
    (an overdue order is expected tomorrow), the same dates as the plain projection."""
    oo = open_orders.dropna(subset=["expected_date"])
    first = oo.groupby("part_id")["expected_date"].min().rename("next_delivery_date")
    qty = oo[oo["expected_date"] == oo["part_id"].map(first)].groupby("part_id")["qty"].sum()
    return pd.concat([first, qty.rename("next_delivery_qty")], axis=1).reset_index()


# ---------------------------------------------------------------------- question box
QUESTION_HELP = [
    "Which parts are at risk?",
    "Why is <part> flagged?",
    "How much <part> do we have?",
    "When will <part> run out?",
    "What orders are open for <part>?",
    "Which orders are overdue?",
    "Who supplies <part>?",
    "Any supplier emails about <part>?",
]
INTENTS = [  # (intent, regex, needs a part) - checked in order, first match wins
    ("why", re.compile(r"\bwhy\b|evidence|reason", re.I), True),
    ("emails", re.compile(r"e-?mail|message|supplier said", re.I), True),
    ("overdue", re.compile(r"overdue|late (orders|po|shipments)|past due", re.I), False),
    ("orders", re.compile(r"\border|\bpo\b|shipment|deliver|arriv|incoming", re.I), True),
    ("supplier", re.compile(r"who (supplies|makes)|supplier|vendor", re.I), True),
    ("run_out", re.compile(r"run out|short|stop the line|days of supply|last", re.I), True),
    ("stock", re.compile(r"how (much|many)|stock|on hand|inventory|have", re.I), True),
    ("at_risk", re.compile(r"risk|flag|alert|stop|short|danger|which parts", re.I), False),
]


def answer(plant: Plant, question: str, asof: str, version: str) -> dict:
    """Answer only from query results. Returns text (built from the rows), the table and the query used.
    No language model: questions outside the known patterns are declined."""
    q = question.strip()
    part = plant.find_part(q) if q else None
    intent = None
    for name, rx, needs_part in INTENTS:
        if rx.search(q):
            if needs_part and part is None:
                if name in ("run_out", "stock"):        # "which parts will run out?" without a part
                    continue
            intent = name
            break
    if intent is None and part is not None:
        intent = "stock"
    if intent is None:
        return dict(ok=False, text="I can only answer questions about this plant's data, in these forms: "
                    + "; ".join(QUESTION_HELP), table=None, source=None)
    needs_part = next(n for i, _, n in INTENTS if i == intent)
    if needs_part and part is None:
        return dict(ok=False, text="I couldn't find a part name or part ID (like P007) in the question, "
                    "so I have nothing to look up.", table=None, source=None)

    risk = plant.at_risk(asof, version)
    vlabel = VERSIONS[version]["short"]
    name = None
    if part:
        r = risk.set_index("part_id").loc[part]
        name = f"{r['part_name']} ({part})"

    if intent == "at_risk":
        ev = plant.early(asof, version).set_index("part_id")["evidence"]
        t = risk[risk["early_warning"]][["part_id", "part_name", "supplier", "stock_now", "first_short_date",
                                         "lowest_stock_7d"]].copy()
        t["reason"] = [" | ".join(ev[p]) for p in t["part_id"]]
        text = (f"As of {asof}, the {vlabel} early warning flags {len(t)} part(s)"
                + (": " + ", ".join(f"{a} {b}" for a, b in zip(t["part_id"], t["part_name"])) if len(t) else "")
                + ".")
        return dict(ok=True, text=text, table=t, source="parts at risk: early_warning = True")
    if intent == "why":
        w = plant.why(asof, part, version)
        ev = w["evidence"]
        status = "is flagged" if w["alert"] else "is not flagged"
        text = (f"As of {asof}, {name} {status} by the {vlabel} early warning. "
                + ((("Evidence: " if w["alert"] else "Evidence considered: ") + " | ".join(ev)) if ev
                   else "There is no extra evidence for this part."))
        return dict(ok=True, text=text, table=pd.DataFrame({"evidence": ev}),
                    source=f"early_warning() evidence for {part}")
    if intent == "stock":
        t = risk[risk["part_id"] == part][["part_id", "part_name", "stock_now", "safety_stock",
                                            "avg_daily_use", "days_of_supply"]]
        r = t.iloc[0]
        text = (f"As of {asof}, the system shows {int(r['stock_now'])} of {name}; safety stock is "
                f"{int(r['safety_stock'])}, planned use is about {r['avg_daily_use']} a day, "
                f"so about {r['days_of_supply']} days of supply.")
        return dict(ok=True, text=text, table=t, source=f"risk_as_of() row for {part}")
    if intent == "run_out":
        t = risk[risk["part_id"] == part][["part_id", "part_name", "early_warning", "first_short_date",
                                            "lowest_stock_7d", "projection_risk", "days_of_supply"]]
        r = t.iloc[0]
        when = (f"first goes below zero on {r['first_short_date']}" if isinstance(r["first_short_date"], str)
                else "does not go below zero in the next 7 days")
        text = (f"As of {asof}, the {vlabel} projection for {name} {when}; lowest projected stock in 7 days is "
                f"{int(r['lowest_stock_7d'])}. Days of supply: {r['days_of_supply']}.")
        return dict(ok=True, text=text, table=t, source=f"early_warning() + risk_as_of() for {part}")
    if intent == "orders":
        oo = plant.base(asof)["open_orders"]
        t = oo[oo["part_id"] == part][["po_id", "order_date", "promised_date", "expected_date", "qty",
                                       "is_overdue", "arrival_flag"]]
        text = (f"As of {asof}, {name} has {len(t)} open order(s)"
                + (": " + "; ".join(f"{p} for {q} promised {d}" for p, q, d in
                                    zip(t["po_id"], t["qty"], t["promised_date"])) if len(t) else "")
                + ".")
        return dict(ok=True, text=text, table=t, source=f"open_orders.sql for {part}")
    if intent == "overdue":
        oo = plant.base(asof)["open_orders"]
        t = oo[oo["is_overdue"] == 1].merge(plant.parts[["part_id", "part_name", "supplier"]], on="part_id")[
            ["po_id", "part_id", "part_name", "supplier", "promised_date", "qty"]]
        text = f"As of {asof}, {len(t)} open order(s) are past their promised date."
        return dict(ok=True, text=text, table=t, source="open_orders.sql where is_overdue = 1")
    if intent == "supplier":
        t = plant.parts[plant.parts["part_id"] == part]
        r = t.iloc[0]
        text = (f"{name} comes from {r['supplier']}, lead time {r['lead_time_days']} days, "
                + ("single source." if r["single_source"] else "not single source."))
        return dict(ok=True, text=text, table=t, source=f"parts + suppliers for {part}")
    if intent == "emails":
        w = plant.why(asof, part, version, lookback_days=60)
        t = w["emails"][["message_id", "sent_date", "kind", "po_id", "new_date", "cause_text", "subject"]]
        text = (f"In the 60 days up to {asof} there are {len(t)} supplier email(s) about {name}."
                + ("" if w["emails_used"] else " Note: the official early warning does not use emails."))
        return dict(ok=True, text=text, table=t, source=f"email_signals + emails for {part}")
    raise AssertionError(intent)


# ---------------------------------------------------------------------- page 4: results
METHOD_LABELS = {
    "no response": "No response (reference)",
    "1 basic rule": "1. Basic rule: stock below safety stock",
    "2 projection": "2. Projection: stock below zero within 7 days",
    "3 early warning OFFICIAL (no emails)": "3. Early warning, OFFICIAL (no emails)",
    "3b early warning SECONDARY (all evidence)": "3b. Early warning, secondary (all evidence)",
}


def load_results() -> tuple[pd.DataFrame, pd.DataFrame] | None:
    s, b = RESULTS_DIR / "final_test_summary.csv", RESULTS_DIR / "final_test_by_seed.csv"
    if not (s.exists() and b.exists()):
        return None
    summary, by_seed = pd.read_csv(s), pd.read_csv(b)
    summary["method"] = summary["method"].map(METHOD_LABELS).fillna(summary["method"])
    by_seed["method"] = by_seed["method"].map(METHOD_LABELS).fillna(by_seed["method"])
    return summary, by_seed
