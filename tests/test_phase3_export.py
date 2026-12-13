"""Tableau exports: exact columns, complete grid, and no hindsight on any as-of date."""
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from src.pipeline.clean import run
from src.pipeline.export_tableau import PROJ_COLS, RISK_COLS, build_exports
from src.pipeline.risk import risk_as_of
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
                                               "first_short_date"]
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
