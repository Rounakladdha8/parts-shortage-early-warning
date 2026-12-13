"""Export the Phase 3 risk and projection for Tableau, one block per as-of date.

    python -m src.pipeline.export_tableau

Every row is computed with risk_as_of(), so it uses only what was known at the end of its
as_of_date (project rule 4). Writes:
  exports/risk_by_day.csv        one row per as-of date and part
  exports/projection_by_day.csv  one row per as-of date, part and projected day (14 days ahead)

Warm-up: the plan's working weekdays are learned from production history, so as-of dates with
less than 7 days of history would plan zero use on weekdays not seen yet. Exports therefore start
at the first as-of date with 7 calendar days of history (seed 42: 2026-01-11).

risk_by_day.csv also carries, from the existing calculations (display only, no rule changes):
  ew_official_flag, ew_official_lowest_stock_7d, ew_official_evidence
      the OFFICIAL early warning (frozen setting src/evaluate/chosen_setting.json, no emails):
      its flag, the lowest corrected stock in 7 days, and its evidence sentences joined by " | "
  next_delivery_date, next_delivery_qty
      earliest expected arrival among orders open at the as-of date (overdue = tomorrow), and the qty
"""
import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from .clean import DB_PATH
from . import extract_text
from .early_warning import Context, early_warning
from .risk import next_delivery, risk_as_of

ROOT = Path(__file__).resolve().parents[2]
EXPORT_DIR = ROOT / "exports"
OFFICIAL_SETTING = ROOT / "src" / "evaluate" / "chosen_setting.json"
WARMUP_DAYS = 7

RISK_COLS = ["as_of_date", "part_id", "part_name", "supplier", "stock_now", "safety_stock",
             "avg_daily_use", "days_of_supply", "risk", "first_short_date",
             "ew_official_flag", "ew_official_lowest_stock_7d", "ew_official_evidence",
             "next_delivery_date", "next_delivery_qty"]
PROJ_COLS = ["as_of_date", "part_id", "date", "planned_use", "incoming_qty", "projected_balance", "safety_stock"]


def as_of_dates(con) -> list[str]:
    first_prod = con.execute("SELECT MIN(prod_date) FROM production").fetchone()[0]
    start = (date.fromisoformat(first_prod) + timedelta(days=WARMUP_DAYS - 1)).isoformat()
    return [d for (d,) in con.execute(
        "SELECT DISTINCT snapshot_date FROM inventory_snapshots WHERE snapshot_date >= ? ORDER BY 1", (start,))]


def official_setting() -> dict:
    return json.loads(OFFICIAL_SETTING.read_text(encoding="utf-8"))


def build_exports(con) -> tuple[pd.DataFrame, pd.DataFrame]:
    tables = {t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"email_signals", "note_signals"} <= tables:        # Phase 4 text signals, from data/raw
        extract_text.run(con)
    ctx, params = Context.from_db(con), official_setting()
    suppliers = pd.read_sql("SELECT p.part_id, s.name AS supplier FROM parts p "
                            "LEFT JOIN suppliers s ON s.supplier_id = p.supplier_id", con)
    risk_rows, proj_rows = [], []
    for asof in as_of_dates(con):
        out = risk_as_of(con, asof)
        r = out["risk"].rename(columns={"asof_date": "as_of_date", "name": "part_name",
                                        "avg_daily_demand": "avg_daily_use", "first_short_day": "first_short_date"})
        ew = early_warning(out, asof, ctx, params)[["part_id", "alert", "min_balance_7d", "evidence"]]
        ew = ew.rename(columns={"alert": "ew_official_flag", "min_balance_7d": "ew_official_lowest_stock_7d",
                                "evidence": "ew_official_evidence"})
        ew["ew_official_flag"] = ew["ew_official_flag"].astype(bool)
        ew["ew_official_evidence"] = ew["ew_official_evidence"].map(" | ".join)
        r = (r.merge(suppliers, on="part_id", how="left").merge(ew, on="part_id", how="left")
             .merge(next_delivery(out["open_orders"]), on="part_id", how="left"))
        risk_rows.append(r[RISK_COLS])
        p = out["projection"].rename(columns={"asof_date": "as_of_date", "day": "date", "demand": "planned_use",
                                              "receipts": "incoming_qty", "projected_end": "projected_balance"})
        proj_rows.append(p[PROJ_COLS])
    risk = pd.concat(risk_rows, ignore_index=True).sort_values(["as_of_date", "part_id"], ignore_index=True)
    proj = pd.concat(proj_rows, ignore_index=True).sort_values(["as_of_date", "part_id", "date"], ignore_index=True)
    return risk, proj


def main(db_path: Path = DB_PATH, out_dir: Path = EXPORT_DIR):
    con = sqlite3.connect(db_path)
    risk, proj = build_exports(con)
    out_dir.mkdir(parents=True, exist_ok=True)
    risk.to_csv(out_dir / "risk_by_day.csv", index=False)
    proj.to_csv(out_dir / "projection_by_day.csv", index=False)
    print(f"risk_by_day.csv: {len(risk)} rows, as-of {risk.as_of_date.min()} to {risk.as_of_date.max()}")
    print(f"projection_by_day.csv: {len(proj)} rows")
    print(f"official early warning flags: {int(risk.ew_official_flag.sum())} part-days")


if __name__ == "__main__":
    main()
