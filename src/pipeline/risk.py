"""Phase 3: shortage risk per part, as of any date, using only what was known by that date.

    python -m src.pipeline.risk                      # as of the last day in the data
    python -m src.pipeline.risk --asof 2026-02-19    # as of the end of 2026-02-19

The logic lives in plain SQL files in src/pipeline/sql/:
  open_orders.sql  -> which purchase orders count as incoming
  projection.sql   -> day-by-day projected stock (CTEs + running-sum window function)
  risk.sql         -> one row per part: days of supply, first projected shortage, risk level
  buyer_check.sql  -> undated orders too old to count as incoming
"""
import argparse
import sqlite3
from pathlib import Path

import pandas as pd

from .clean import DB_PATH

SQL_DIR = Path(__file__).with_name("sql")
HORIZON_DAYS = 14


def sql(name: str) -> str:
    return (SQL_DIR / f"{name}.sql").read_text(encoding="utf-8")


def risk_as_of(con: sqlite3.Connection, asof: str, horizon: int = HORIZON_DAYS) -> dict:
    """Return {'risk', 'projection', 'open_orders', 'buyer_check'} DataFrames as of the end of `asof`."""
    params = {"asof": asof, "horizon": horizon}
    con.execute("DROP TABLE IF EXISTS temp.open_orders")
    con.execute("DROP TABLE IF EXISTS temp.projection")
    con.execute("CREATE TEMP TABLE open_orders AS " + sql("open_orders"), params)
    con.execute("CREATE TEMP TABLE projection AS " + sql("projection"), params)
    out = {
        "risk": pd.read_sql(sql("risk"), con, params=params),
        "projection": pd.read_sql("SELECT * FROM temp.projection", con),
        "open_orders": pd.read_sql("SELECT * FROM temp.open_orders", con),
        "buyer_check": pd.read_sql(sql("buyer_check"), con, params=params),
    }
    return out


def next_delivery(open_orders: pd.DataFrame) -> pd.DataFrame:
    """Display only: each part's earliest expected delivery among orders open at the as-of date,
    and the quantity of all open orders expected that day. Uses expected_date from open_orders.sql
    (an overdue order is expected tomorrow), the same dates as the plain projection."""
    oo = open_orders.dropna(subset=["expected_date"])
    first = oo.groupby("part_id")["expected_date"].min().rename("next_delivery_date")
    qty = oo[oo["expected_date"] == oo["part_id"].map(first)].groupby("part_id")["qty"].sum()
    return pd.concat([first, qty.rename("next_delivery_qty")], axis=1).reset_index()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", help="YYYY-MM-DD (default: last snapshot date)")
    ap.add_argument("--db", default=str(DB_PATH))
    args = ap.parse_args()
    con = sqlite3.connect(args.db)
    asof = args.asof or con.execute("SELECT MAX(snapshot_date) FROM inventory_snapshots").fetchone()[0]
    out = risk_as_of(con, asof)
    pd.set_option("display.width", 220, "display.max_columns", 30)
    cols = ["part_id", "name", "stock_now", "safety_stock", "days_of_supply", "min_projected_7d",
            "first_short_day", "risk", "open_orders", "overdue_orders", "next_promised_date", "plan_change_ahead"]
    print(f"Shortage risk as of end of {asof} (next 7 days):")
    print(out["risk"][cols].to_string(index=False))
    if len(out["buyer_check"]):
        print("\nBuyer check (no usable arrival date, >14 days past promise):")
        print(out["buyer_check"].to_string(index=False))


if __name__ == "__main__":
    main()
