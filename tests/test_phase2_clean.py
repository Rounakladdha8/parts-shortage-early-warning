"""Phase 2 tests: the cleaner accounts for every row, and its output matches the answer key.

Tests may read answers/ (they are the evaluation); the pipeline itself never does.
"""
import json
import re
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from src.generate.generate import generate
from src.pipeline.clean import run

ROOT = Path(__file__).resolve().parents[1]
RAW_TABLES = {"parts": ["parts"], "suppliers": ["suppliers"], "shipments": ["shipments"],
              "inventory_counts": ["inventory_snapshots", "cycle_counts"], "production": ["production"],
              "plan_changes": ["plan_changes"]}


@pytest.fixture(scope="module")
def seed42(tmp_path_factory):
    db = tmp_path_factory.mktemp("clean") / "plant.sqlite"
    return run(ROOT / "data" / "raw", db), db, ROOT / "answers"


@pytest.fixture(scope="module")
def seed43(tmp_path_factory):
    base = tmp_path_factory.mktemp("s43")
    generate(43, base / "raw", base / "answers")
    return run(base / "raw", base / "plant.sqlite"), base / "plant.sqlite", base / "answers"


@pytest.fixture(params=["seed42", "seed43"])
def result(request):
    return request.getfixturevalue(request.param)


def test_every_raw_row_is_kept_or_rejected(result):
    out, _, _ = result
    rej = out["clean"]["rejected_rows"]
    for raw_name, clean_names in RAW_TABLES.items():
        n_raw = len(out["raw"][raw_name])
        n_clean = sum(len(out["clean"][c]) for c in clean_names)
        n_rej = (rej["table_name"] == raw_name).sum()
        assert n_raw == n_clean + n_rej, f"{raw_name}: {n_raw} raw != {n_clean} clean + {n_rej} rejected"


def test_clean_values_are_canonical(result):
    _, db, _ = result
    con = sqlite3.connect(db)
    iso = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    for table, cols in {"shipments": ["order_date", "promised_date"], "production": ["prod_date"],
                        "plan_changes": ["change_date", "affected_date"], "inventory_snapshots": ["snapshot_date"]}.items():
        for c in cols:
            vals = [v for (v,) in con.execute(f"SELECT {c} FROM {table}")]
            assert all(iso.match(v) for v in vals), (table, c)
    parts = {p for (p,) in con.execute("SELECT part_id FROM parts")}
    for table in ("shipments", "inventory_snapshots", "cycle_counts"):
        assert {p for (p,) in con.execute(f"SELECT DISTINCT part_id FROM {table}")} <= parts
    assert {l for (l,) in con.execute("SELECT DISTINCT location FROM inventory_snapshots")} == {"WH-MAIN", "LINESIDE-1"}
    assert {s for (s,) in con.execute("SELECT DISTINCT shift FROM production")} == {"A", "B"}
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    con.close()


def test_shipments_match_the_truth(result):
    """Part ids and dates of every kept PO equal the true values (checks aliases and date parsing)."""
    out, _, answers = result
    clean = out["clean"]["shipments"].set_index("po_id")
    true = pd.read_csv(answers / "true_shipments.csv", dtype=str).set_index("po_id").loc[clean.index]
    assert (clean["part_id"] == true["part_id"]).all()
    assert (clean["order_date"] == true["order_date"]).all()
    assert (clean["promised_date"] == true["promised_date"]).all()
    arrived = clean["actual_date"].notna()
    assert (clean.loc[arrived, "actual_date"] == true.loc[arrived, "actual_date"]).all()


def test_snapshots_match_true_system_stock(result):
    """Warehouse + line side on each day equals the true system quantity, wherever both rows survived."""
    out, _, answers = result
    s = out["clean"]["inventory_snapshots"]
    both = s.groupby(["snapshot_date", "part_id"]).filter(lambda g: len(g) == 2)
    total = both.groupby(["snapshot_date", "part_id"])["system_qty"].sum().rename("clean")
    true = pd.read_csv(answers / "true_daily_stock.csv").set_index(["date", "part_id"])["system_qty"]
    joined = pd.concat([total, true], axis=1, join="inner")
    assert len(joined) > 3000
    assert (joined["clean"] == joined["system_qty"]).all()


def test_planted_mess_is_caught(seed42):
    """Every defect in the mess log is either rejected or fixed (checked by kind)."""
    out, _, answers = seed42
    mess = pd.read_csv(answers / "mess_log.csv", dtype=str)
    rej, fix = out["clean"]["rejected_rows"], out["clean"]["cleaning_log"]
    counts = mess.groupby(["table", "issue"]).size()
    r = lambda t, reason: ((rej["table_name"] == t) & rej["reason"].str.contains(reason, regex=False)).sum()
    f = lambda t, rule: ((fix["table_name"] == t) & (fix["rule"] == rule)).sum()
    assert r("shipments", "exact duplicate") == counts["shipments", "exact_duplicate"]
    assert r("shipments", "qty_ordered") == counts["shipments", "negative_qty"]
    assert r("shipments", "unknown_id") == counts["shipments", "unknown_part"]
    assert f("shipments", "arrival_before_order") == counts["shipments", "received_before_ordered"]
    assert f("shipments", "received_without_date") == counts["shipments", "received_without_date"]
    assert f("shipments", "qty_received_implausible") == counts["shipments", "qty_typo_x10"]
    assert r("inventory_counts", "duplicate") == counts["inventory_counts", "duplicate_scan"]
    assert r("inventory_counts", "system_qty missing") == counts["inventory_counts", "missing_system_qty"]
    assert r("inventory_counts", "placeholder") + r("inventory_counts", "10x") == counts["inventory_counts", "qty_typo_99999"]
    assert r("inventory_counts", "counted_qty negative") == counts["inventory_counts", "negative_count"]
    assert r("production", "exact duplicate") == counts["production", "exact_duplicate"]
    assert r("production", "superseded") == counts["production", "corrected_reentry"]
    assert f("production", "built_outside_0_to_planned") == counts["production", "built_above_planned_typo"]
    assert r("plan_changes", "exact duplicate") == counts["plan_changes", "exact_duplicate"]
    assert r("parts", "duplicate part_id") == 1 and r("suppliers", "duplicate supplier_id") == 1


def test_corrections_keep_the_later_row(seed42):
    out, _, _ = seed42
    rej = out["clean"]["rejected_rows"]
    sup = rej[rej["reason"].str.startswith("superseded")]
    prod = out["clean"]["production"]
    for _, r in sup.iterrows():
        raw = json.loads(r["raw_values"])
        kept = prod[(prod["source_row"] > int(r["source_row"]))]
        assert len(kept) > 0, raw   # the kept row for that shift comes later in the file


def test_text_sources_loaded_completely(seed42):
    out, _, answers = seed42
    assert len(out["clean"]["emails"]) == len(pd.read_csv(answers / "email_truth.csv"))
    assert out["clean"]["emails"]["supplier_id"].notna().all()
    assert len(out["clean"]["shift_notes"]) == pd.read_csv(answers / "note_truth.csv")["note_id"].nunique()
