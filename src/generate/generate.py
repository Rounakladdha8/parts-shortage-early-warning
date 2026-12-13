"""Phase 1 entry point: generate one SIMULATED dataset and its answer key.

    python -m src.generate.generate                 # seed 42 -> data/raw + answers/
    python -m src.generate.generate --dev           # seeds 43-46 too (build/tune runs)
    python -m src.generate.generate --eval          # 20 held-out seeds (ONLY for the final Phase 5 test)

Raw data (what the plant has)       -> data/raw/                 (pipeline reads this)
Answer key (what really happened)   -> answers/                  (pipeline NEVER reads this)
Extra dev runs (seeds 43-46)        -> data/dev_runs/seed_N/raw + answers/dev_runs/seed_N/
Held-out runs (seeds 1001-1020)     -> data/eval_runs/seed_N/raw + answers/eval_runs/seed_N/
"""
import argparse
import json
from datetime import timedelta
from pathlib import Path

import pandas as pd

from . import config as C
from . import messify as M
from .simulate import split
from .text import render_emails, render_notes
from .truth import build_world_with_truth

ROOT = Path(__file__).resolve().parents[2]


def iso(day):
    return (C.START_DATE + timedelta(days=int(day))).isoformat() if day is not None else ""


def generate(seed: int, raw_dir: Path, answers_dir: Path) -> dict:
    world = build_world_with_truth(seed)
    raw_dir.mkdir(parents=True, exist_ok=True)
    answers_dir.mkdir(parents=True, exist_ok=True)
    log = M.MessLog()

    # ---------------- raw data (messy) ----------------
    tables = {
        "parts": M.parts_table(seed, log),
        "suppliers": M.suppliers_table(seed, log),
        "shipments": M.shipments_table(seed, world, log),
        "inventory_counts": M.inventory_table(seed, world, log),
        "production": M.production_table(seed, world, log),
        "plan_changes": M.plan_changes_table(seed, world, log),
    }
    for name, df in tables.items():
        df.to_csv(raw_dir / f"{name}.csv", index=False)
    emails, email_truth = render_emails(seed, world)
    notes, note_truth = render_notes(seed, world)
    (raw_dir / "supplier_emails.txt").write_text(emails, encoding="utf-8")
    (raw_dir / "shift_notes.txt").write_text(notes, encoding="utf-8")

    # ---------------- answer key (truth) ----------------
    (answers_dir / "README.md").write_text(
        "# ANSWER KEY - do not use in the pipeline or app\n\n"
        "These files record what REALLY happened in the simulation (seed %d).\n"
        "Only the evaluation code (Phase 4 extraction scoring, Phase 5 backtest scoring)\n"
        "may read them, and only AFTER the pipeline has produced its outputs.\n" % seed, encoding="utf-8")
    scen = [{k: (iso(v) if k in ("start_day", "first_signal_day") else v) for k, v in s.items()} for s in world["scenarios"]]
    for s, raw in zip(scen, world["scenarios"]):
        s["start_date"] = s.pop("start_day")
        s["first_signal_date"] = s.pop("first_signal_day")
        log_ = world["scenario_log"].get(raw["scenario_id"], {})
        for k in ("po_id", "loss_qty"):
            if k in log_:
                s[k] = log_[k]
        for k in ("promised_day", "actual_day", "email_day", "note_day"):
            if log_.get(k) is not None:
                s[k.replace("_day", "_date")] = iso(log_[k])
    (answers_dir / "scenarios.json").write_text(json.dumps({"seed": seed, "scenarios": scen}, indent=2), encoding="utf-8")

    ev = pd.DataFrame([dict(event_id=e["event_id"], part_id=e["part_id"], first_stop_date=iso(e["first_day"]),
                            last_stop_date=iso(e["last_day"]), stop_days=e["stop_days"], stop_shifts=e["stop_shifts"],
                            lost_packs=e["lost_packs"], cause_types="|".join(e["cause_types"]),
                            cause_origins="|".join(e["cause_origins"]),
                            scenario_ids="|".join(e["causes"]), first_signal_date=iso(e["first_signal_day"]),
                            warning_possible_days=e["warning_possible_days"]) for e in world["events"]])
    ev.to_csv(answers_dir / "true_shortage_events.csv", index=False)
    pd.DataFrame([dict(date=iso(s["day"]), shift=s["shift"], part_id=s["part_id"], short_packs=s["short_packs"],
                       scenario_ids="|".join(s["causes"])) for s in world["stops"]]
                 ).to_csv(answers_dir / "true_stops_by_shift.csv", index=False)
    pd.DataFrame([dict(date=iso(s["day"]), part_id=s["part_id"], system_qty=s["system_qty"],
                       physical_qty=s["physical_qty"]) for s in world["snapshots"]]
                 ).to_csv(answers_dir / "true_daily_stock.csv", index=False)
    pd.DataFrame([dict(po_id=p["po_id"], part_id=p["part_id"], supplier_id=p["supplier_id"],
                       order_date=iso(p["order_day"]), promised_date=iso(p["promised_day"]),
                       actual_date=iso(p["actual_day"]), qty_ordered=p["qty_ordered"],
                       qty_received=p["qty_received"], qty_rejected=p["qty_rejected"],
                       delay_days=p["actual_day"] - p["promised_day"], scenario_id=p["scenario_id"] or "")
                  for p in world["pos"]]).to_csv(answers_dir / "true_shipments.csv", index=False)
    pd.DataFrame([dict(supplier_id=s, stated_on_time=v["stated"], true_on_time=v["true"]) for s, v in C.SUPPLIER.items()]
                 ).to_csv(answers_dir / "true_supplier_performance.csv", index=False)
    pd.DataFrame(email_truth).to_csv(answers_dir / "email_truth.csv", index=False)
    pd.DataFrame(note_truth).to_csv(answers_dir / "note_truth.csv", index=False)
    pd.DataFrame(log.rows).to_csv(answers_dir / "mess_log.csv", index=False)
    return world


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=C.DEV_SEED)
    ap.add_argument("--dev", action="store_true", help="also generate dev seeds 43-46")
    ap.add_argument("--eval", action="store_true", help="generate the 20 held-out seeds (Phase 5 only)")
    args = ap.parse_args()
    if args.dev:
        for s in C.DEV_SEEDS:
            if s == C.DEV_SEED:
                continue
            w = generate(s, ROOT / "data" / "dev_runs" / f"seed_{s}" / "raw", ROOT / "answers" / "dev_runs" / f"seed_{s}")
            print(f"seed {s}: {len({x['day'] for x in w['stops']})} line-stop days, {len(w['events'])} shortage events")
    if args.eval:
        for s in C.EVAL_SEEDS:
            generate(s, ROOT / "data" / "eval_runs" / f"seed_{s}" / "raw", ROOT / "answers" / "eval_runs" / f"seed_{s}")
            print(f"seed {s} done")
    if not args.eval:
        w = generate(args.seed, ROOT / "data" / "raw", ROOT / "answers")
        days = len({s["day"] for s in w["stops"]})
        print(f"seed {args.seed}: {len(w['pos'])} POs, {days} line-stop days, {len(w['events'])} shortage events")


if __name__ == "__main__":
    main()
