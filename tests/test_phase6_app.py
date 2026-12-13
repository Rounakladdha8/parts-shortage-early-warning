"""Phase 6: the Streamlit app shows the frozen methods, uses only what was known by the as-of day,
and the question box answers only from query results."""
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from app import logic
from src.pipeline import extract_text
from src.pipeline.clean import run
from src.pipeline.early_warning import early_warning
from tests.test_phase3_risk import truncate_to

ROOT = Path(__file__).resolve().parents[1]
DAYS = ["2026-01-20", "2026-03-10", "2026-05-15"]


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("p6") / "plant.sqlite"
    return logic.ensure_db(path, ROOT / "data" / "raw")


@pytest.fixture(scope="module")
def plant(db):
    return logic.Plant(db)


def test_versions_use_the_frozen_settings(plant):
    assert plant.settings["official"]["use_emails"] is False
    assert plant.settings["secondary"]["use_emails"] is True
    assert list(logic.VERSIONS)[0] == "official"          # official is the default


@pytest.mark.parametrize("version", ["official", "secondary"])
@pytest.mark.parametrize("asof", DAYS)
def test_at_risk_matches_the_phase5_method(plant, asof, version):
    """The app's flag is exactly the frozen early_warning() result, not a re-implementation."""
    df = plant.at_risk(asof, version)
    ew = early_warning(plant.base(asof), asof, plant.ctx, logic.load_setting(version))
    assert set(df.loc[df["early_warning"], "part_id"]) == set(ew.loc[ew["alert"], "part_id"])
    assert len(df) == len(plant.parts)


@pytest.mark.parametrize("asof", DAYS)
def test_no_hindsight(db, plant, tmp_path, asof):
    """The page as of day d is the same on a database cut off at d (emails/notes after d removed too)."""
    con = truncate_to(db, tmp_path / "cut.sqlite", asof)
    con.execute("DELETE FROM emails WHERE sent_date > ?", (asof,))
    con.execute("DELETE FROM shift_notes WHERE note_date > ?", (asof,))
    con.commit()
    extract_text.run(con)
    con.close()
    cut = logic.Plant(tmp_path / "cut.sqlite")
    for v in logic.VERSIONS:
        a = plant.at_risk(asof, v).drop(columns=["reasons"])
        b = cut.at_risk(asof, v).drop(columns=["reasons"])
        assert a.equals(b), v


def test_official_evidence_never_cites_emails(plant):
    for asof in plant.days[::7]:
        ew = plant.early(asof, "official")
        assert not any("MSG-" in e for ev in ew["evidence"] for e in ev)


def test_question_box_answers_from_queries(plant):
    asof = "2026-03-10"
    a = logic.answer(plant, "Which parts are at risk?", asof, "official")
    flagged = plant.at_risk(asof, "official").query("early_warning")["part_id"]
    assert a["ok"] and set(a["table"]["part_id"]) == set(flagged)
    a = logic.answer(plant, "How much P007 do we have?", asof, "official")
    stock = int(plant.base(asof)["risk"].set_index("part_id").at["P007", "stock_now"])
    assert a["ok"] and f"shows {stock} of" in a["text"]
    a = logic.answer(plant, "who supplies the pyro fuse", asof, "official")
    assert a["ok"] and "Brightfjord" in a["text"]


@pytest.mark.parametrize("q", ["what is the weather", "tell me a joke", ""])
def test_question_box_declines_other_questions(plant, q):
    assert not logic.answer(plant, q, "2026-03-10", "official")["ok"]


def test_question_box_needs_a_known_part(plant):
    a = logic.answer(plant, "why is the flux capacitor flagged?", "2026-03-10", "official")
    assert not a["ok"] and "couldn't find a part" in a["text"]


def test_results_page_reads_the_held_out_summary():
    res = logic.load_results()
    assert res is not None
    summary, by_seed = res
    assert any("OFFICIAL" in m for m in summary["method"])
    assert any("secondary" in m for m in summary["method"])
    assert any("Basic rule" in m for m in summary["method"])
    assert by_seed["seed"].nunique() == 20


def test_app_runs_every_page():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=300).run()
    assert not at.exception
    assert any("simulated" in c.value.lower() for c in at.caption)
    for page in ["Why is this flagged?", "Ask a question", "Results"]:
        at.sidebar.radio[0].set_value(page).run()
        assert not at.exception, page
    at.sidebar.radio[0].set_value("Ask a question").run()
    at.text_input[0].set_value("Which parts are at risk?").run()
    assert not at.exception and at.info


@pytest.mark.parametrize("asof", DAYS)
def test_next_delivery_is_from_open_orders_at_asof(plant, asof):
    """Display-only columns: earliest expected date of orders open at the as-of day, qty due that day."""
    df = plant.at_risk(asof, "official").set_index("part_id")
    oo = plant.base(asof)["open_orders"]
    for pid, row in df.iterrows():
        o = oo[(oo["part_id"] == pid) & oo["expected_date"].notna()]
        if o.empty:
            assert pd.isna(row["next_delivery_date"])
            continue
        first = o["expected_date"].min()
        assert first > asof                       # never a delivery already in the past
        assert row["next_delivery_date"] == first
        assert row["next_delivery_qty"] == o.loc[o["expected_date"] == first, "qty"].sum()


def test_default_day_is_the_example_day():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=300).run()
    assert at.sidebar.select_slider[0].value == "2026-03-27"
    assert "example day: stock count mismatch" in at.header[0].value


def test_projection_chart_is_display_only_and_clean(plant):
    """Calendar days as ordinal labels (no time zone shift, one label per day, no hours), plain and
    corrected projections plus ONE dashed safety-stock line in a legend, chart fits the container width."""
    from app import charts
    w = plant.why("2026-03-27", "P002", "official")
    spec = charts.projection_chart(w["projection"], w["row"]["safety_stock"], w["corrected"]).to_dict()
    assert spec["width"] == "container"
    lines, safety, zero = spec["layer"]
    x = lines["encoding"]["x"]
    assert x["type"] == "ordinal" and x["axis"]["labelOverlap"] is False
    labels = x["sort"]
    assert len(labels) == len(set(labels)) == len(w["projection"])
    assert labels[0] == "Sat 28 Mar" and ":" not in "".join(labels)
    color = lines["encoding"]["color"]
    assert color["scale"]["domain"] == [charts.PLAIN, charts.CORRECTED, charts.SAFETY]
    assert color["legend"]["labelLimit"] == 0
    rows = pd.DataFrame(spec["datasets"][lines["data"]["name"]])
    assert (rows["series"] == charts.PLAIN).sum() == len(w["projection"])
    assert (rows["series"] == charts.CORRECTED).sum() == len(w["corrected"]) == 7
    safety_rows = pd.DataFrame(spec["datasets"][safety["data"]["name"]])
    assert set(safety_rows["stock"]) == {w["row"]["safety_stock"]}      # one horizontal line
    assert spec["layer"][1]["encoding"]["strokeDash"]["scale"]["range"][2] == [6, 4]


@pytest.mark.parametrize("version", ["official", "secondary"])
@pytest.mark.parametrize("asof", DAYS + ["2026-03-27"])
def test_corrected_projection_is_what_the_alert_used(plant, asof, version):
    """The orange line is the Phase 5 calculation itself: its minimum and first day below zero
    are exactly the alert's min_balance_7d and first_short_day."""
    ew = plant.early(asof, version).set_index("part_id")
    cp = plant.corrected_projection(asof, version)
    for pid, g in cp.groupby("part_id"):
        assert round(g["balance"].min()) == ew.at[pid, "min_balance_7d"]
        below = g[g["balance"] < 0]
        first = below["day"].iloc[0] if len(below) else None
        assert first == ew.at[pid, "first_short_day"] or (first is None and pd.isna(ew.at[pid, "first_short_day"]))


def test_with_projection_does_not_change_the_result(plant):
    asof = "2026-03-27"
    for v in logic.VERSIONS:
        plain = early_warning(plant.base(asof), asof, plant.ctx, logic.load_setting(v))
        res, _ = early_warning(plant.base(asof), asof, plant.ctx, logic.load_setting(v), with_projection=True)
        assert plain.equals(res)


def test_question_box_shows_reason_text(plant):
    a = logic.answer(plant, "Which parts are at risk?", "2026-03-10", "official")
    assert "reason" in a["table"] and "reasons" not in a["table"]
    ev = plant.early("2026-03-10", "official").set_index("part_id")["evidence"]
    for pid, reason in zip(a["table"]["part_id"], a["table"]["reason"]):
        assert reason == " | ".join(ev[pid]) and reason


def test_slider_shows_date_only_and_legend_shows_full_names():
    import json
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=300).run()
    s = at.sidebar.select_slider[0]
    assert s.format_func(s.value) == "2026-03-27"
    at.sidebar.radio[0].set_value("Results").run()
    specs = [json.loads(c.proto.spec) for c in at.get("arrow_vega_lite_chart")]
    legends = [sp["encoding"]["color"]["legend"] for sp in specs if sp.get("mark", {}).get("type") == "circle"]
    assert legends and legends[0]["labelLimit"] == 0
