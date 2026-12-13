"""Score the Phase 4 rule-based extraction against the answer key (evaluation only).

    python -m src.evaluate.score_extraction          # dev seeds 42-46

This is the ONLY kind of code allowed to read answers/. It runs AFTER the pipeline, on its output,
and never feeds anything back into it.

Emails: kind accuracy on all emails; for delay / early / confirmation emails, is the part right,
        is the new date the one the supplier STATED (that is what the email says; whether the
        supplier was right is a separate question, reported as "stated date = real arrival").
Notes:  for each kind of signal, precision (found signals that are real) and recall (real
        signals that were found). A signal about a part must name the right part to count.
"""
import sqlite3
import tempfile
from pathlib import Path

import pandas as pd

from src.pipeline import clean, extract_text

ROOT = Path(__file__).resolve().parents[2]
TRUE_KIND = {"delay": "delay", "pull_in": "pull_in", "confirm": "confirm",
             "invoice": "other", "holiday": "other", "price": "other"}
PART_KINDS = {"shortage", "missing_stock", "part_scrap", "looks_low"}


def seed_paths(seed: int) -> tuple[Path, Path]:
    if seed == 42:
        return ROOT / "data" / "raw", ROOT / "answers"
    return ROOT / "data" / "dev_runs" / f"seed_{seed}" / "raw", ROOT / "answers" / "dev_runs" / f"seed_{seed}"


def extract_for(raw_dir: Path) -> dict:
    db = Path(tempfile.mkdtemp()) / "plant.sqlite"
    clean.run(raw_dir, db)
    con = sqlite3.connect(db)
    out = extract_text.run(con)
    con.close()
    return out


def score_emails(es: pd.DataFrame, truth: pd.DataFrame) -> dict:
    t = truth.rename(columns={"email_id": "message_id"}).merge(es, on="message_id", suffixes=("_true", ""))
    t["kind_true"] = t["kind_true"].map(TRUE_KIND)
    dated = t[t["kind_true"].isin(["delay", "pull_in", "confirm"])]
    delay = t[t["kind_true"] == "delay"]
    cause_true = delay["cause"].str.removeprefix("a ").str.lower()
    return {
        "emails": len(t),
        "kind_correct": (t["kind"] == t["kind_true"]).mean(),
        "dated_emails": len(dated),
        "part_correct": (dated["part_id"] == dated["part_id_true"]).mean(),
        "new_date_correct": (dated["new_date"] == dated["stated_new_date"]).mean(),
        "delay_emails": len(delay),
        "delay_part_correct": (delay["part_id"] == delay["part_id_true"]).mean() if len(delay) else None,
        "delay_date_correct": (delay["new_date"] == delay["stated_new_date"]).mean() if len(delay) else None,
        "delay_cause_correct": (delay["cause_text"].str.lower() == cause_true).mean() if len(delay) else None,
        "delay_no_po_number": int((delay["mentions_po"] == "False").sum()),
        "stated_date_is_real_arrival": (delay["stated_new_date"] == delay["true_actual_date"]).mean() if len(delay) else None,
        "errors": dated[(dated["part_id"] != dated["part_id_true"]) | (dated["new_date"] != dated["stated_new_date"])]
                  [["message_id", "kind_true", "part_id_true", "part_id", "stated_new_date", "new_date", "date_found_by"]],
    }


def score_notes(ns: pd.DataFrame, truth: pd.DataFrame) -> pd.DataFrame:
    def keys(df):
        part = df["part_id"].fillna("").where(df["kind"].isin(PART_KINDS), "")
        return set(zip(df["note_id"], df["kind"], part))
    found, real = keys(ns), keys(truth)
    rows = []
    for kind in sorted({k for _, k, _ in real | found}):
        f = {x for x in found if x[1] == kind}
        r = {x for x in real if x[1] == kind}
        rows.append(dict(kind=kind, real=len(r), found=len(f), correct=len(f & r),
                         precision=len(f & r) / len(f) if f else None, recall=len(f & r) / len(r) if r else None))
    return pd.DataFrame(rows)


def main(seeds=(42, 43, 44, 45, 46)):
    pd.set_option("display.width", 200)
    email_rows, note_tables = [], []
    for s in seeds:
        raw, ans = seed_paths(s)
        out = extract_for(raw)
        e = score_emails(out["email_signals"], pd.read_csv(ans / "email_truth.csv", dtype=str, keep_default_na=False))
        email_rows.append({"seed": s, **{k: v for k, v in e.items() if k != "errors"}})
        if len(e["errors"]):
            print(f"seed {s} email misses:\n{e['errors'].to_string(index=False)}\n")
        n = score_notes(out["note_signals"], pd.read_csv(ans / "note_truth.csv", dtype=str, keep_default_na=False)
                        .replace({"part_id": {"": None}}))
        note_tables.append(n.assign(seed=s))
    print("EMAILS")
    print(pd.DataFrame(email_rows).round(3).to_string(index=False))
    notes = pd.concat(note_tables).groupby("kind")[["real", "found", "correct"]].sum()
    notes["precision"] = (notes["correct"] / notes["found"]).round(3)
    notes["recall"] = (notes["correct"] / notes["real"]).round(3)
    print("\nNOTES (seeds 42-46 together)")
    print(notes.to_string())


if __name__ == "__main__":
    main()
