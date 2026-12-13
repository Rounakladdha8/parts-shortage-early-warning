"""Phase 3 tests: the SQL projection on a tiny hand-made database, and no hindsight on real data."""
import shutil
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from src.pipeline.clean import SCHEMA, run
from src.pipeline.risk import risk_as_of

ROOT = Path(__file__).resolve().parents[1]
ASOF = date(2026, 3, 10)                     # a Tuesday
D = lambda k: (ASOF + timedelta(days=k)).isoformat()   # day offset from ASOF as text


def tiny_db(tmp_path, shipments=(), plan_changes=(), drop_line_snapshot=False):
    """One part (qty 2 per pack, safety stock 20). Plan 10 packs/day Mon-Sat for the last 28 days.
    Stock at ASOF: WH 80 + LINE 20 = 100."""
    con = sqlite3.connect(tmp_path / "t.sqlite")
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    con.execute("INSERT INTO parts VALUES ('P001','Test Part','S01',1.0,2,10,20,10,1,2)")
    for k in range(-27, 1):
        if (ASOF + timedelta(days=k)).weekday() != 6:
            for sh in "AB":
                con.execute("INSERT INTO production (prod_date, shift, planned_units, downtime_min, source_row) "
                            "VALUES (?,?,5,0,2)", (D(k), sh))
    for k, wh, line in [(-1, 90, 20), (0, 80, 20)]:
        con.execute("INSERT INTO inventory_snapshots VALUES (?,?, 'P001','WH-MAIN',?,2)", (D(k), D(k) + " 23:55:00", wh))
        if not (drop_line_snapshot and k == 0):
            con.execute("INSERT INTO inventory_snapshots VALUES (?,?, 'P001','LINESIDE-1',?,2)", (D(k), D(k) + " 23:55:00", line))
    for i, (order, promised, actual, qty, flag) in enumerate(shipments):
        con.execute("INSERT INTO shipments (po_id, part_id, order_date, promised_date, actual_date, qty_ordered, "
                    "arrival_flag, source_row) VALUES (?,?,?,?,?,?,?,2)",
                    (f"PO-{i}", "P001", D(order), D(promised), None if actual is None else D(actual), qty, flag))
    for changed, affected, new in plan_changes:
        con.execute("INSERT INTO plan_changes VALUES (?,?,10,?,NULL,2)", (D(changed), D(affected), new))
    con.commit()
    return con


def expected_balance(start, receipts: dict, plan_override: dict | None = None, days=14):
    plan_override = plan_override or {}
    bal, out = start, []
    for k in range(1, days + 1):
        plan = plan_override.get(k, 10 if (ASOF + timedelta(days=k)).weekday() != 6 else 0)
        bal += receipts.get(k, 0) - plan * 2
        out.append(bal)
    return out


def test_running_balance_matches_hand_calculation(tmp_path):
    con = tiny_db(tmp_path, shipments=[(-5, 3, None, 50, None)])
    proj = risk_as_of(con, D(0))["projection"]
    assert list(proj["projected_end"]) == expected_balance(100, {3: 50})


def test_missing_snapshot_carries_forward(tmp_path):
    con = tiny_db(tmp_path, drop_line_snapshot=True)
    r = risk_as_of(con, D(0))["risk"].iloc[0]
    assert r["stock_now"] == 80 + 20 and r["oldest_snapshot_used"] == D(-1)


def test_only_plan_changes_entered_by_asof_count(tmp_path):
    con = tiny_db(tmp_path, plan_changes=[(-1, 2, 15), (1, 3, 30)])   # second one is entered tomorrow
    proj = risk_as_of(con, D(0))["projection"]
    assert list(proj["projected_end"]) == expected_balance(100, {}, {2: 15})


def test_which_orders_count_as_incoming(tmp_path):
    con = tiny_db(tmp_path, shipments=[
        (-9, -2, -2, 11, None),   # arrived before ASOF: already in stock, not incoming
        (-9, 2, 4, 12, None),     # arrived AFTER ASOF: on ASOF it is still open -> incoming on its promise
        (1, 5, None, 13, None),   # ordered after ASOF: unknown
        (-9, -1, None, 14, None), # overdue, not arrived: assumed tomorrow, flagged
    ])
    oo = risk_as_of(con, D(0))["open_orders"].set_index("qty")
    assert set(oo.index) == {12, 14}
    assert oo.loc[12, "expected_date"] == D(2) and oo.loc[12, "is_overdue"] == 0
    assert oo.loc[14, "expected_date"] == D(1) and oo.loc[14, "is_overdue"] == 1


def test_undated_orders_count_until_promise_plus_14(tmp_path):
    con = tiny_db(tmp_path, shipments=[
        (-30, -10, None, 21, "received_without_date"),   # 10 days past promise: still incoming
        (-30, -14, None, 22, "arrival_before_order"),    # exactly 14 days: still incoming
        (-30, -15, None, 23, "received_without_date"),   # 15 days: dropped, buyer check
    ])
    out = risk_as_of(con, D(0))
    assert set(out["open_orders"]["qty"]) == {21, 22}
    assert list(out["buyer_check"]["qty_ordered"]) == [23]


@pytest.mark.parametrize("start_wh, receipt, expected", [
    # next 7 days have 6 working days x 20 parts = 120 used
    (80, 0, "HIGH"),     # 100 - 120 = -20: below zero inside 7 days
    (80, 200, "LOW"),    # 100 + 200 - 120 = 180: never below safety stock (20)
    (80, 30, "MEDIUM"),  # 100 + 30 - 120 = 10: stays >= 0 but dips below safety stock
])
def test_risk_levels(tmp_path, start_wh, receipt, expected):
    con = tiny_db(tmp_path, shipments=[(-5, 1, None, receipt, None)] if receipt else [])
    r = risk_as_of(con, D(0))["risk"].iloc[0]
    assert r["risk"] == expected, r.to_dict()


# ------------------------------------------------------------- no hindsight on the real data
def truncate_to(db_src: Path, db_dst: Path, asof: str):
    """A copy of the database holding only what was known at the end of `asof`."""
    shutil.copy(db_src, db_dst)
    con = sqlite3.connect(db_dst)
    con.execute("DELETE FROM inventory_snapshots WHERE snapshot_date > ?", (asof,))
    con.execute("DELETE FROM cycle_counts WHERE count_date > ?", (asof,))
    con.execute("DELETE FROM production WHERE prod_date > ?", (asof,))
    con.execute("DELETE FROM plan_changes WHERE change_date > ?", (asof,))
    con.execute("DELETE FROM shipments WHERE order_date > ?", (asof,))
    con.execute("UPDATE shipments SET actual_date = NULL, qty_received = NULL, qty_rejected = NULL, "
                "status_at_extract = 'Open' WHERE actual_date > ?", (asof,))
    con.commit()
    return con


@pytest.fixture(scope="module")
def real_db(tmp_path_factory):
    db = tmp_path_factory.mktemp("p3") / "plant.sqlite"
    run(ROOT / "data" / "raw", db)
    return db


@pytest.mark.parametrize("asof", ["2026-01-20", "2026-02-19", "2026-04-01", "2026-05-15", "2026-06-25"])
def test_no_hindsight(real_db, tmp_path, asof):
    """Risk computed on the full database equals risk computed on a copy cut off at `asof`."""
    full = risk_as_of(sqlite3.connect(real_db), asof)
    cut = risk_as_of(truncate_to(real_db, tmp_path / "cut.sqlite", asof), asof)
    for key in ("risk", "projection", "open_orders", "buyer_check"):
        pd.testing.assert_frame_equal(full[key].reset_index(drop=True), cut[key].reset_index(drop=True))


def test_every_part_gets_a_row(real_db):
    r = risk_as_of(sqlite3.connect(real_db), "2026-03-01")["risk"]
    assert len(r) == 20 and set(r["risk"]) <= {"HIGH", "MEDIUM", "LOW"}
