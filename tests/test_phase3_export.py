"""Tableau exports: exact columns, complete grid, and no hindsight on any as-of date."""
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from src.pipeline.clean import run
from src.pipeline import extract_text
from src.pipeline.early_warning import Context, early_warning
from src.pipeline.export_tableau import PROJ_COLS, RISK_COLS, build_exports, official_setting
from src.pipeline.risk import next_delivery, risk_as_of
from tests.test_phase3_risk import truncate_to

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def exports(tmp_path_factory):
    db = tmp_path_factory.mktemp("exp") / "plant.sqlite"
    run(ROOT / "data" / "raw", db)
    risk, proj = build_exports(sqlite3.connect(db))
    return db, risk, proj


def test_columns_are_exactly_as_requested(exports):
    _, risk, proj = exports
    assert list(risk.columns) == RISK_COLS == ["as_of_date", "part_id", "part_name", "supplier", "stock_now",
                                               "safety_stock", "avg_daily_use", "days_of_supply", "risk",
                                               "first_short_date", "ew_official_flag",
                                               "ew_official_lowest_stock_7d", "ew_official_evidence",
                                               "next_delivery_date", "next_delivery_qty"]
    assert list(proj.columns) == PROJ_COLS == ["as_of_date", "part_id", "date", "planned_use", "incoming_qty",
                                               "projected_balance", "safety_stock"]


def test_grid_is_complete(exports):
    _, risk, proj = exports
    assert not risk.duplicated(["as_of_date", "part_id"]).any()
    assert (risk.groupby("as_of_date").size() == 20).all()
    assert (proj.groupby(["as_of_date", "part_id"]).size() == 14).all()
    assert risk["as_of_date"].min() == "2026-01-11"          # warm-up week skipped
    assert risk["supplier"].notna().all()


def test_projection_dates_are_after_as_of(exports):
    _, _, proj = exports
    assert (proj["date"] > proj["as_of_date"]).all()


def test_first_short_date_only_when_high(exports):
    _, risk, _ = exports
    assert (risk["first_short_date"].notna() == (risk["risk"] == "HIGH")).all()


@pytest.mark.parametrize("asof", ["2026-02-19", "2026-05-15"])
def test_export_rows_use_only_what_was_known(exports, tmp_path, asof):
    db, risk, proj = exports
    cut = risk_as_of(truncate_to(db, tmp_path / "cut.sqlite", asof), asof)
    got = risk[risk.as_of_date == asof].set_index("part_id").sort_index()
    want = cut["risk"].set_index("part_id").sort_index()
    assert (got["risk"] == want["risk"]).all() and (got["stock_now"] == want["stock_now"]).all()
    got_p = proj[proj.as_of_date == asof].sort_values(["part_id", "date"])["projected_balance"].tolist()
    assert got_p == cut["projection"].sort_values(["part_id", "day"])["projected_end"].tolist()


def test_official_setting_is_the_frozen_no_emails_one():
    assert official_setting()["use_emails"] is False


@pytest.mark.parametrize("asof", ["2026-02-21", "2026-03-27", "2026-05-15"])
def test_early_warning_columns_match_phase5(exports, asof):
    """The export's early-warning columns are exactly the frozen official early_warning() output."""
    db, risk, _ = exports
    con = sqlite3.connect(db)
    base = risk_as_of(con, asof)
    ew = early_warning(base, asof, Context.from_db(con), official_setting()).set_index("part_id").sort_index()
    got = risk[risk.as_of_date == asof].set_index("part_id").sort_index()
    assert (got["ew_official_flag"] == ew["alert"].astype(bool)).all()
    assert (got["ew_official_lowest_stock_7d"] == ew["min_balance_7d"]).all()
    assert (got["ew_official_evidence"] == ew["evidence"].map(" | ".join)).all()
    nd = next_delivery(base["open_orders"]).set_index("part_id")
    assert got["next_delivery_date"].equals(nd["next_delivery_date"].reindex(got.index))
    assert (got["next_delivery_date"].dropna() > asof).all()


@pytest.mark.parametrize("asof", ["2026-03-27", "2026-05-15"])
def test_early_warning_columns_use_only_what_was_known(exports, tmp_path, asof):
    db, risk, _ = exports
    con = truncate_to(db, tmp_path / "cut.sqlite", asof)
    con.execute("DELETE FROM emails WHERE sent_date > ?", (asof,))
    con.execute("DELETE FROM shift_notes WHERE note_date > ?", (asof,))
    con.commit()
    extract_text.run(con)
    ew = early_warning(risk_as_of(con, asof), asof, Context.from_db(con), official_setting())
    ew = ew.set_index("part_id").sort_index()
    got = risk[risk.as_of_date == asof].set_index("part_id").sort_index()
    assert (got["ew_official_flag"] == ew["alert"].astype(bool)).all()
    assert (got["ew_official_evidence"] == ew["evidence"].map(" | ".join)).all()
