"""Summarize Phase 2: counts of every fix and rejection, and messy rows before and after.

    python -m src.pipeline.report_cleaning
"""
import sqlite3

import pandas as pd

from .clean import DB_PATH, RAW_DIR, read_raw

CLEAN_TABLE = {"shipments": "shipments", "production": "production", "parts": "parts",
               "suppliers": "suppliers", "inventory_counts": None}


def main():
    con = sqlite3.connect(DB_PATH)
    log = pd.read_sql("SELECT * FROM cleaning_log", con)
    rej = pd.read_sql("SELECT * FROM rejected_rows", con)
    pd.set_option("display.width", 220, "display.max_colwidth", 80, "display.max_rows", 200)

    print("=== FIXES by table and rule ===")
    print(log.groupby(["table_name", "rule"]).size().rename("fixes").to_string())
    print(f"total fixes: {len(log)}  (in {log.groupby(['table_name', 'source_row']).ngroups} rows)\n")
    print("=== REJECTED rows by table and reason ===")
    print(rej.groupby(["table_name", "reason"]).size().rename("rows").to_string())
    print(f"total rejected: {len(rej)}\n")

    print("=== 5 messy rows: before (raw) and after (clean) ===")
    for raw_name in ("shipments", "inventory_counts", "production", "parts", "suppliers"):
        fixes = log[log["table_name"] == raw_name]
        src = fixes.groupby("source_row").size().sort_values(ascending=False).index[0]
        raw = read_raw(RAW_DIR, raw_name).loc[int(src)]
        if raw_name == "inventory_counts":
            clean = pd.read_sql(f"SELECT * FROM cycle_counts WHERE source_row={src} UNION ALL "
                                f"SELECT snapshot_date, snapshot_ts, part_id, location, system_qty, NULL, NULL, source_row "
                                f"FROM inventory_snapshots WHERE source_row={src}", con)
        else:
            clean = pd.read_sql(f"SELECT * FROM {CLEAN_TABLE[raw_name]} WHERE source_row={src}", con)
        print(f"\n--- {raw_name}.csv line {src} ---")
        print("BEFORE:", raw.to_dict())
        print("AFTER: ", clean.iloc[0].to_dict())
        print("FIXES: ", "; ".join(f"{r.column_name}: {r.rule}" for r in fixes[fixes["source_row"] == src].itertuples()))
    con.close()


if __name__ == "__main__":
    main()
