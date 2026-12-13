"""Export the Phase 3 risk and projection for Tableau, one block per as-of date.

    python -m src.pipeline.export_tableau

Every row is computed with risk_as_of(), so it uses only what was known at the end of its
as_of_date (project rule 4). Writes:
  exports/risk_by_day.csv        one row per as-of date and part
  exports/projection_by_day.csv  one row per as-of date, part and projected day (14 days ahead)

Warm-up: the plan's working weekdays are learned from production history, so as-of dates with
less than 7 days of history would plan zero use on weekdays not seen yet. Exports therefore start
at the first as-of date with 7 calendar days of history (seed 42: 2026-01-11).
"""
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from .clean import DB_PATH
from .risk import risk_as_of

ROOT = Path(__file__).resolve().parents[2]
EXPORT_DIR = ROOT / "exports"
WARMUP_DAYS = 7

RISK_COLS = ["as_of_date", "part_id", "part_name", "supplier", "stock_now", "safety_stock",
             "avg_daily_use", "days_of_supply", "risk", "first_short_date"]
PROJ_COLS = ["as_of_date", "part_id", "date", "planned_use", "incoming_qty", "projected_balance", "safety_stock"]


def as_of_dates(con) -> list[str]:
    first_prod = con.execute("SELECT MIN(prod_date) FROM production").fetchone()[0]
    start = (date.fromisoformat(first_prod) + timedelta(days=WARMUP_DAYS - 1)).isoformat()
    return [d for (d,) in con.execute(
        "SELECT DISTINCT snapshot_date FROM inventory_snapshots WHERE snapshot_date >= ? ORDER BY 1", (start,))]


def build_exports(con) -> tuple[pd.DataFrame, pd.DataFrame]:
    suppliers = pd.read_sql("SELECT p.part_id, s.name AS supplier FROM parts p "
                            "LEFT JOIN suppliers s ON s.supplier_id = p.supplier_id", con)
    risk_rows, proj_rows = [], []
    for asof in as_of_dates(con):
        out = risk_as_of(con, asof)
        r = out["risk"].rename(columns={"asof_date": "as_of_date", "name": "part_name",
                                        "avg_daily_demand": "avg_daily_use", "first_short_day": "first_short_date"})
        risk_rows.append(r.merge(suppliers, on="part_id", how="left")[RISK_COLS])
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


if __name__ == "__main__":
    main()
