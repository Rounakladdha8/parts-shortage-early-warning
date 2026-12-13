"""Pick the planted shortage causes ("scenarios") for one seed.

Each seed gets 8 scenarios at random times and on random parts:
  3 x late_supplier  - one purchase order arrives 7-14 days after its promised date
  2 x wrong_count    - a chunk of physical stock disappears but the system still shows it
  1 x high_scrap     - one part is damaged at its station for 10-16 days (40-70% extra used),
                       and pack scrap at end-of-line test rises too
  2 x plan_change    - the daily build plan goes up 25-40% for 10-20 days

A scenario is planted, not guaranteed: whether it really stops the line is decided
by the simulation, and the answers record what actually happened.
"""
from . import config as C
from .rand import krng

SCENARIO_MIX = ["late_supplier"] * 3 + ["wrong_count"] * 2 + ["high_scrap"] + ["plan_change"] * 2
FIRST_DAY, LAST_DAY = 20, 165   # keep scenarios away from the edges of the 180 days

# One shared pool of reasons per direction. Planted and normal plan increases draw from
# the SAME pool, so the reason text cannot give away which changes were planted.
INCREASE_REASONS = ["Customer pull-in", "Holiday make-up", "Model mix change"]
DECREASE_REASONS = ["Customer push-out", "Capacity rebalance", "Model mix change"]


def sample_scenarios(seed: int) -> list[dict]:
    rng = krng(seed, "scenarios")
    kinds = [str(k) for k in rng.permutation(SCENARIO_MIX)]
    slot_len = (LAST_DAY - FIRST_DAY) // len(kinds)          # one time slot per scenario, no overlap
    scenarios = []
    for i, kind in enumerate(kinds):
        slot_start = FIRST_DAY + i * slot_len
        d0 = int(slot_start + rng.integers(0, slot_len - 6))
        sc = {"scenario_id": f"SC{i + 1}", "type": kind, "start_day": d0}
        if kind == "late_supplier":
            sc["part_id"] = str(rng.choice(C.PART_IDS))
            sc["delay_days"] = int(rng.integers(7, 15))
            sc["email_prob"] = 0.75                         # supplier warns us 3 times in 4
        elif kind == "wrong_count":
            sc["part_id"] = str(rng.choice(C.PART_IDS))
            sc["loss_fraction"] = round(float(rng.uniform(0.45, 0.70)), 2)
            sc["note_prob"] = 0.6                           # someone writes it in a shift note
        elif kind == "high_scrap":
            sc["part_id"] = str(rng.choice(C.PART_IDS))    # this part gets damaged at its station
            sc["length_days"] = int(rng.integers(10, 17))
            sc["part_scrap_rate"] = round(float(rng.uniform(0.40, 0.70)), 2)   # extra parts scrapped per part used
            sc["pack_scrap_rate"] = 0.06                    # some defects escape to end-of-line test
        elif kind == "plan_change":
            sc["part_id"] = None
            sc["notice_days"] = int(rng.integers(3, 11))    # change entered this many days before it applies
            sc["length_days"] = int(rng.integers(10, 21))
            sc["factor"] = round(float(rng.uniform(1.25, 1.40)), 2)
            # own keyed draw, so choosing a reason does not shift any other random choice
            sc["reason"] = str(krng(seed, "plan_reason", sc["scenario_id"]).choice(INCREASE_REASONS))
        scenarios.append(sc)
    return scenarios


def sample_background_plan_changes(seed: int) -> list[dict]:
    """Small, normal plan changes (+/-5-15%, 1-5 days). Not shortage causes by design."""
    rng = krng(seed, "bg_plan")
    out = []
    for i in range(8):
        affected = int(rng.integers(5, C.N_DAYS - 5))
        out.append({
            "change_day": affected - int(rng.integers(2, 11)),
            "first_affected_day": affected,
            "length_days": int(rng.integers(1, 6)),
            "factor": round(float(rng.choice([0.85, 0.9, 0.95, 1.05, 1.1])), 2),
        })
        up = out[-1]["factor"] > 1
        out[-1]["reason"] = str(rng.choice(INCREASE_REASONS if up else DECREASE_REASONS))
    return out
