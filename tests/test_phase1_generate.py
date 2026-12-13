"""Phase 1 tests: is the simulated data reproducible, messy, honest and separated from its answers?"""
import hashlib
import re
from pathlib import Path

import pandas as pd
import pytest

from src.generate import config as C
from src.generate.generate import generate
from src.generate.truth import build_world_with_truth

ROOT = Path(__file__).resolve().parents[1]

SPEC_COLUMNS = {
    "parts": ["part_id", "name", "supplier_id", "unit_cost", "qty_per_unit", "lead_time_days",
              "safety_stock", "order_multiple", "single_source"],
    "suppliers": ["supplier_id", "name", "region", "on_time_rate"],
    "shipments": ["po_id", "part_id", "order_date", "promised_date", "actual_date", "qty_ordered",
                  "qty_received", "qty_rejected", "carrier", "status"],
    "inventory_counts": ["timestamp", "part_id", "location", "system_qty", "counted_qty", "counter_id"],
    "production": ["date", "shift", "planned_units", "built_units", "downtime_min", "scrap_qty", "stop_reason"],
    "plan_changes": ["change_date", "affected_date", "old_units", "new_units", "reason"],
}


@pytest.fixture(scope="module")
def dev(tmp_path_factory):
    base = tmp_path_factory.mktemp("dev")
    world = generate(C.DEV_SEED, base / "raw", base / "answers")
    return base, world


def read_raw(base, name):
    return pd.read_csv(base / "raw" / f"{name}.csv", dtype=str, keep_default_na=False)


def folder_hash(folder: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(folder.iterdir()):
        h.update(f.name.encode()); h.update(f.read_bytes())
    return h.hexdigest()


# ---------------------------------------------------------------- reproducibility
def test_same_seed_same_files(dev, tmp_path):
    base, _ = dev
    generate(C.DEV_SEED, tmp_path / "raw", tmp_path / "answers")
    assert folder_hash(base / "raw") == folder_hash(tmp_path / "raw")
    assert folder_hash(base / "answers") == folder_hash(tmp_path / "answers")


def test_different_seed_different_world():
    a, b = build_world_with_truth(43), build_world_with_truth(44)
    assert [s["start_day"] for s in a["scenarios"]] != [s["start_day"] for s in b["scenarios"]]


def test_eval_seeds_are_separate_from_dev():
    assert C.DEV_SEED not in C.EVAL_SEEDS and len(C.EVAL_SEEDS) == 20


# ---------------------------------------------------------------- shape matches the spec
def test_raw_files_have_spec_columns(dev):
    base, _ = dev
    for name, cols in SPEC_COLUMNS.items():
        assert list(read_raw(base, name).columns) == cols, name
    assert (base / "raw" / "supplier_emails.txt").stat().st_size > 0
    assert (base / "raw" / "shift_notes.txt").stat().st_size > 0


def test_every_column_is_in_the_data_dictionary():
    text = (ROOT / "docs" / "data_dictionary.md").read_text(encoding="utf-8")
    for name, cols in SPEC_COLUMNS.items():
        assert f"{name}.csv" in text
        for c in cols:
            assert f"| {c} |" in text, f"{name}.{c} missing from dictionary"


# ---------------------------------------------------------------- answers stay separate
def test_raw_data_does_not_leak_answers(dev):
    base, _ = dev
    for f in (base / "raw").iterdir():
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"\bSC\d\b", text), f"scenario id leaked into {f.name}"
        for word in ("scenario", "planted", "physical_qty", "true_"):
            assert word not in text.lower(), f"'{word}' leaked into {f.name}"


# (the pipeline/app guard lives in tests/test_guards.py)


@pytest.mark.parametrize("seed", C.DEV_SEEDS)
def test_plan_change_reasons_do_not_reveal_planted_changes(seed):
    """Planted and normal increases share one reason pool, so the reason text is no clue."""
    from src.generate.scenarios import DECREASE_REASONS, INCREASE_REASONS, all_possible_causes
    from src.generate.simulate import build_plan
    scen = all_possible_causes(seed)
    _, changes = build_plan(seed, scen, {s["scenario_id"] for s in scen})
    planted = [c for c in changes if c["scenario_id"] and c["scenario_id"].startswith("SC")]
    normal_up = [c for c in changes if not (c["scenario_id"] or "").startswith("SC") and c["new_units"] > c["old_units"]]
    assert planted, "every seed plants plan changes"
    for c in planted + normal_up:
        assert c["reason"] in INCREASE_REASONS, c
    for c in changes:
        if c["new_units"] < c["old_units"]:
            assert c["reason"] in DECREASE_REASONS, c
    # the planted reasons come from exactly the pool normal increases use (nothing planted-only)
    assert all(s["reason"] in INCREASE_REASONS for s in scen if s["type"] == "plan_change")


# ---------------------------------------------------------------- the mess is really there
def test_mess_is_present(dev):
    base, _ = dev
    inv = read_raw(base, "inventory_counts")
    assert inv.duplicated().sum() > 50                                   # duplicate scans
    assert (inv["system_qty"] == "").sum() > 0                           # missing values
    assert inv["location"].nunique() >= 5                                # location spellings
    ship = read_raw(base, "shipments")
    styles = {"iso": r"^\d{4}-\d{2}-\d{2}$", "us": r"^\d{2}/\d{2}/\d{4}$", "mon": r"^\d{2}-[A-Z][a-z]{2}-\d{4}$",
              "eu": r"^\d{2}\.\d{2}\.\d{4}$", "slash": r"^\d{4}/\d{2}/\d{2}$"}
    found = {k for k, rx in styles.items() if ship["order_date"].str.match(rx).any()}
    assert found == set(styles), f"date styles found: {found}"
    assert (~ship["part_id"].str.fullmatch(r"P\d{3}")).sum() > 10         # inconsistent part ids
    assert ship.duplicated().sum() > 0
    emails = (base / "raw" / "supplier_emails.txt").read_text(encoding="utf-8")
    assert len(re.findall(r"(?i)new eta|pushed to|will now arrive|revised delivery", emails)) >= 3


# ---------------------------------------------------------------- physics of the true world
def test_true_world_is_physically_sound(dev):
    _, w = dev
    for row in w["production"]:
        assert 0 <= row["built_units"] <= row["planned_units"]
        assert row["built_units"] + row["scrap_qty"] == row["started"]
    for po in w["pos"]:
        assert po["actual_day"] >= po["order_day"]
        assert 0 <= po["qty_rejected"] <= po["qty_received"] <= po["qty_ordered"]
    assert min(s["physical_qty"] for s in w["snapshots"]) >= 0


def test_no_scenarios_means_few_stops():
    """Without planted causes the line should rarely stop: shortages are not random noise."""
    from src.generate.scenarios import sample_scenarios
    from src.generate.simulate import simulate
    w = simulate(C.DEV_SEED, sample_scenarios(C.DEV_SEED), enabled=set())
    assert len({s["day"] for s in w["stops"]}) <= 5


@pytest.mark.parametrize("seed", C.DEV_SEEDS)
def test_large_normal_plan_increases_look_like_planted_ones(seed):
    """3 per seed, same size and notice as planted ones; two short (2-5 days), one longer (8-15)."""
    from src.generate.scenarios import all_possible_causes, plan_window
    causes = all_possible_causes(seed)
    normal = [s for s in causes if s["origin"] == "normal"]
    assert len(normal) == 3 and all(s["type"] == "plan_change" for s in normal)
    assert sorted(s["length_days"] for s in normal)[:2] <= [5, 5] and max(s["length_days"] for s in normal) >= 8
    for s in normal:
        assert 1.25 <= s["factor"] <= 1.40 and 3 <= s["notice_days"] <= 10
    # increases never stack on top of each other
    windows = [set(plan_window(s)) for s in causes if s["type"] == "plan_change"]
    assert sum(len(w) for w in windows) == len(set().union(*windows))


@pytest.mark.parametrize("seed", C.DEV_SEEDS)
def test_every_large_increase_is_a_tested_cause(seed):
    """No plan increase of +20% or more may escape the what-if check."""
    from src.generate.scenarios import all_possible_causes
    from src.generate.simulate import build_plan
    causes = all_possible_causes(seed)
    _, changes = build_plan(seed, causes, {s["scenario_id"] for s in causes})
    big = [c for c in changes if c["new_units"] >= 1.2 * c["old_units"]]
    assert big and all(c["scenario_id"] for c in big)


@pytest.mark.parametrize("seed", C.DEV_SEEDS[1:])
def test_other_dev_seeds_plant_working_causes(seed):
    w = build_world_with_truth(seed)
    assert len(w["events"]) > 0
    assert sum(s["caused_stop"] for s in w["scenarios"] if s["origin"] == "planted") >= 4


def test_stops_from_normal_increases_are_credited_to_plan_change(dev):
    _, w = dev
    by_id = {s["scenario_id"]: s for s in w["scenarios"]}
    for e in w["events"]:
        for c in e["causes"]:
            if c != "background" and by_id[c]["origin"] == "normal":
                assert "plan_change" in e["cause_types"] and "normal" in e["cause_origins"]


def test_truth_events_have_causes_and_signals(dev):
    base, w = dev
    ev = pd.read_csv(base / "answers" / "true_shortage_events.csv")
    assert len(ev) > 0
    planted = ev[ev["cause_types"] != "background"]
    assert planted["first_signal_date"].notna().all()
    assert (planted["warning_possible_days"] >= 0).all()   # a signal can never come after the stop
    stopped_types = {t for s in w["scenarios"] if s["caused_stop"] for t in [s["type"]]}
    assert len(stopped_types) >= 3, stopped_types
