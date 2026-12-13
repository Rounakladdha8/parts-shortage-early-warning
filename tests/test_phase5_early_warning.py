"""Phase 5 tests: each early-warning rule on a tiny database, episodes, and no hindsight on real data."""
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from src.evaluate.backtest import episodes
from src.pipeline import clean, extract_text
from src.pipeline.early_warning import Context, early_warning
from src.pipeline.risk import risk_as_of
from tests.test_phase3_risk import D, tiny_db, truncate_to

ROOT = Path(__file__).resolve().parents[1]
QUIET = dict(use_emails=True, use_count_gaps=True, use_usage_ratio=False, use_note_alerts=True)


def ctx_for(con, emails=(), notes=(), counts=()):
    ctx = Context(
        parts=pd.read_sql("SELECT * FROM parts", con),
        email_signals=pd.DataFrame(list(emails), columns=["message_id", "sent_date", "kind", "po_id", "part_id",
                                                          "new_date", "cause_text"]),
        note_signals=pd.DataFrame(list(notes), columns=["note_id", "note_date", "part_id"]),
        counts=pd.DataFrame(list(counts), columns=["part_id", "count_date", "location", "system_qty", "counted_qty"]),
        stock_by_day=pd.DataFrame(columns=["part_id", "snapshot_date", "system_qty", "n"]),
        receipts=pd.DataFrame(columns=["part_id", "actual_date", "good_qty"]),
        planned=pd.DataFrame(columns=["prod_date", "planned_units"]), qty={"P001": 2})
    return ctx


def run_ew(con, ctx, **params):
    return early_warning(risk_as_of(con, D(0)), D(0), ctx, {**QUIET, **params}).iloc[0]


# stock 100, use 20 per working day; a 200 delivery promised in 2 days keeps it safe
SAFE = [(-10, 2, None, 200, None)]


def test_safe_without_news(tmp_path):
    con = tiny_db(tmp_path, shipments=SAFE)
    assert not run_ew(con, ctx_for(con))["alert"]


def test_delay_email_moves_the_order(tmp_path):
    con = tiny_db(tmp_path, shipments=SAFE)
    ctx = ctx_for(con, emails=[("M1", D(-1), "delay", "PO-0", "P001", D(9), "port congestion")])
    r = run_ew(con, ctx)
    assert r["alert"] and any("now due" in e for e in r["evidence"])


def test_email_for_an_arrived_po_does_not_touch_other_orders(tmp_path):
    """Regression for the bug found on the dev seeds: an old email's date must not jump to the next order."""
    con = tiny_db(tmp_path, shipments=[(-20, -5, -5, 50, None)] + SAFE)   # PO-0 arrived, PO-1 open
    ctx = ctx_for(con, emails=[("M1", D(-8), "delay", "PO-0", "P001", D(-5), "customs")])
    assert not run_ew(con, ctx)["alert"]


def test_email_without_po_only_for_orders_that_existed(tmp_path):
    con = tiny_db(tmp_path, shipments=[(-1, 2, None, 200, None)])          # ordered AFTER the email
    ctx = ctx_for(con, emails=[("M1", D(-3), "delay", None, "P001", D(9), "customs")])
    assert not run_ew(con, ctx)["alert"]


@pytest.mark.parametrize("days_late, grace, alert", [(1, 2, False), (3, 2, True)])
def test_silent_lateness(tmp_path, days_late, grace, alert):
    con = tiny_db(tmp_path, shipments=[(-20, -days_late, None, 200, None)])
    assert run_ew(con, ctx_for(con), overdue_grace_days=grace)["alert"] == alert


def test_count_gap_lowers_stock(tmp_path):
    con = tiny_db(tmp_path, shipments=[(-10, 4, None, 200, None)])          # 100 - 3 days x 20 = 40 left: safe
    ctx = ctx_for(con, counts=[("P001", D(0), "WH-MAIN", 80, 30)])          # 50 missing
    r = run_ew(con, ctx)
    assert r["alert"] and any("found vs" in e for e in r["evidence"])


def test_missing_stock_note_alerts_until_counted(tmp_path):
    con = tiny_db(tmp_path, shipments=SAFE)
    note = ("N-1", D(-2), "P001")
    assert run_ew(con, ctx_for(con, notes=[note]))["alert"]
    counted = ctx_for(con, notes=[note], counts=[("P001", D(-1), "WH-MAIN", 80, 80)])
    assert not run_ew(con, counted)["alert"]


def test_episodes_group_alerts_less_than_8_days_apart():
    a = pd.DataFrame({"day": ["2026-03-01", "2026-03-02", "2026-03-08", "2026-03-16"], "part_id": "P001"})
    assert list(episodes(a)["start"]) == ["2026-03-01", "2026-03-16"]


@pytest.mark.parametrize("asof", ["2026-02-19", "2026-05-15"])
def test_early_warning_has_no_hindsight(tmp_path, asof):
    db = tmp_path / "full.sqlite"
    clean.run(ROOT / "data" / "raw", db)
    full = sqlite3.connect(db)
    extract_text.run(full)
    cut = truncate_to(db, tmp_path / "cut.sqlite", asof)
    for t, col in [("email_signals", "sent_date"), ("note_signals", "note_date")]:
        cut.execute(f"DELETE FROM {t} WHERE {col} > ?", (asof,))
    cut.commit()
    a = early_warning(risk_as_of(full, asof), asof, Context.from_db(full))
    b = early_warning(risk_as_of(cut, asof), asof, Context.from_db(cut))
    pd.testing.assert_frame_equal(a, b)
