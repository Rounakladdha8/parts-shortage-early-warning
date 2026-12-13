"""Phase 4 tests: the extraction rules on hand-written cases, then a regression check vs the answer key."""
import sqlite3
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from src.evaluate.score_extraction import extract_for, score_emails, score_notes
from src.pipeline import clean
from src.pipeline.extract_text import PartFinder, extract_email, extract_note, find_dates, infer_year

ROOT = Path(__file__).resolve().parents[1]
SENT = date(2026, 3, 1)


@pytest.mark.parametrize("text, expected", [
    ("arrive on 2026-03-04", "2026-03-04"),
    ("arrive on 03/04/2026", "2026-03-04"),            # US: month first
    ("arrive on 04.03.2026", "2026-03-04"),            # Europe: day first
    ("arrive on 04.03.", "2026-03-04"),                # Europe, no year
    ("arrive on 4 March 2026", "2026-03-04"),
    ("arrive on Mar 4, 2026", "2026-03-04"),
    ("arrive on March 4", "2026-03-04"),               # no year
    ("arrive on Wed Mar 4", "2026-03-04"),             # weekday + no year
    ("arrive on 4-Mar", "2026-03-04"),
])
def test_date_formats(text, expected):
    assert find_dates(text, SENT)[0][1] == expected


def test_missing_year_crosses_new_year():
    assert infer_year(1, 3, date(2025, 12, 28)) == date(2026, 1, 3)     # sent in Dec, date in Jan
    assert infer_year(12, 30, date(2026, 1, 2)) == date(2025, 12, 30)   # a few days back stays in the old year


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    db = tmp_path_factory.mktemp("p4") / "plant.sqlite"
    clean.run(ROOT / "data" / "raw", db)
    return sqlite3.connect(db)


def email(subject, body, sent="2026-03-01", sup="S05"):
    return {"message_id": "M", "sent_date": sent, "supplier_id": sup, "subject": subject, "body": body}


def test_quoted_old_date_is_ignored(con):
    e = extract_email(email("RE: revised ship date",
                            "Due to port congestion, our lid shipment will now arrive on 03/09/2026 instead of 03/05/2026."
                            "\n\n> On 03/05/2026, buyer wrote:\n> Please confirm delivery on 03/05/2026."),
                      PartFinder(con), {})
    assert (e["kind"], e["part_id"], e["new_date"], e["cause_text"]) == ("delay", "P008", "2026-03-09", "port congestion")


def test_holiday_notice_is_not_a_delay(con):
    e = extract_email(email("Plant holiday notice", "Our plant will be closed on 03/10/2026 for a public holiday."),
                      PartFinder(con), {})
    assert e["kind"] == "other" and e["new_date"] is None


def test_po_number_beats_part_name(con):
    e = extract_email(email("Delivery update PO-10001", "PO-10001 slips about 3 days (customs clearance). New ETA 2026-03-09."),
                      PartFinder(con), {"PO-10001": "P001"})
    assert (e["part_id"], e["part_found_by"], e["cause_category"]) == ("P001", "po_number", "logistics")


def test_longest_name_wins(con):
    f = PartFinder(con)
    assert f.find("the Enclosure Lower Tray is late")[0] == "P007"
    assert f.find("pack lid shortage")[0] == "P008"
    assert f.find("a trayful of nothing")[0] is None                   # no match inside another word


def test_note_with_several_signals(con):
    row = {"note_id": "N-1", "note_date": "2026-05-01", "shift": "A",
           "text": "Ran out of LV-HARN, lost 44 min. Scheduler says plan goes up to ~162/day from May 19."}
    sig = {s["kind"]: s for s in extract_note(row, PartFinder(con))}
    assert sig["shortage"]["part_id"] == "P011" and sig["shortage"]["qty"] == 44
    assert sig["plan_heads_up"]["qty"] == 162 and sig["plan_heads_up"]["date"] == "2026-05-19"


# ------------------------------------------------------------------ regression vs the answer key (seed 42)
@pytest.fixture(scope="module")
def scored():
    out = extract_for(ROOT / "data" / "raw")
    e = score_emails(out["email_signals"], pd.read_csv(ROOT / "answers" / "email_truth.csv", dtype=str, keep_default_na=False))
    n = score_notes(out["note_signals"], pd.read_csv(ROOT / "answers" / "note_truth.csv", dtype=str, keep_default_na=False)
                    .replace({"part_id": {"": None}}))
    return e, n


def test_email_scores_seed42(scored):
    e, _ = scored
    assert e["kind_correct"] >= 0.95 and e["new_date_correct"] >= 0.95 and e["part_correct"] >= 0.95
    # every remaining part miss is a PO whose shipment row was rejected in cleaning
    assert set(e["errors"]["part_id"].isna()) <= {True}


def test_note_scores_seed42(scored):
    _, n = scored
    assert (n["precision"] >= 0.95).all() and (n["recall"] >= 0.95).all()
