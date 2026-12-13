"""Work out the TRUE cause of every line stop, using "what if" re-runs.

Method (counterfactual attribution):
  "Scenario" here means every possible cause we test: the 8 planted scenarios AND the
  large normal plan increases (origin "normal"), so a stop caused by a big normal plan
  increase is credited to a plan change too, not hidden as "background".

  1. Run the world with every scenario on.                  -> the stops we record
  2. For each scenario, run it again with only that one off.
  3. A stop (day, part) is CAUSED by a scenario if BOTH:
       a) it disappears when that scenario is removed, and
       b) the scenario could physically reach that part on that day
          (its "influence window", see influence_window below).
     Stops no scenario explains are "background" (normal supplier lateness,
     counter mistakes, bad luck).

Why (b)? Removing an early scenario shifts the days later orders are placed,
which reshuffles later luck (a butterfly effect). Without (b), a day-160 stop on
one part could be "blamed" on a day-30 delay of a different part.

Because every random draw is keyed (see rand.py), the re-runs share the same luck.
Only the removed scenario and its knock-on effects change.

The results are written ONLY to the answers folder.
"""
from collections import defaultdict

from . import config as C
from .scenarios import all_possible_causes
from .simulate import simulate

EVENT_GAP_DAYS = 3   # stop days for the same part closer than this belong to one event


def first_signal_day(sc: dict, world: dict):
    """Earliest day the planted cause left a trace in the recorded data (None if never)."""
    log = world["scenario_log"].get(sc["scenario_id"], {})
    if sc["type"] == "late_supplier":
        if "promised_day" not in log:
            return None, "not applied (no PO in range)"
        overdue = log["promised_day"] + 1                      # an open PO past its promise date
        if log.get("email_day") is not None and log["email_day"] < overdue:
            return log["email_day"], "supplier email"
        return overdue, "PO overdue"
    if sc["type"] == "wrong_count":
        cands = []
        if log.get("note_day") is not None:
            cands.append((log["note_day"], "shift note"))
        for c in world["counts"]:
            if (c["part_id"] == sc["part_id"] and c["day"] >= sc["start_day"]
                    and c["system_qty"] > 0 and c["counted_qty"] < 0.9 * c["system_qty"]):
                cands.append((c["day"], "cycle count gap"))
                break
        return min(cands) if cands else (None, "no trace")
    if sc["type"] == "high_scrap":
        return sc["start_day"], "production scrap"
    if sc["type"] == "plan_change":
        return sc["start_day"], "plan change entered"
    return None, "unknown"


def influence_window(sc: dict, world: dict, part: str):
    """Days (first, last) on which this scenario could cause a shortage of `part`, or None.
    After a disturbance ends, the plant's ordering needs about one lead time to catch up."""
    lead = C.PART[part]["lead"]
    log = world["scenario_log"].get(sc["scenario_id"], {})
    if sc["type"] == "late_supplier":
        if part != sc["part_id"] or "actual_day" not in log:
            return None
        return sc["start_day"], log["actual_day"] + 2             # until the late delivery lands
    if sc["type"] == "wrong_count":
        if part != sc["part_id"]:
            return None
        posts = [c["post_day"] for c in world["counts"]
                 if c["part_id"] == part and c["day"] >= sc["start_day"]]
        fixed = min(posts) if posts else C.N_DAYS                  # system corrected on this day
        return sc["start_day"], fixed + lead + 5
    if sc["type"] == "high_scrap":
        if part != sc["part_id"]:
            return None
        return sc["start_day"], sc["start_day"] + sc["length_days"] + lead + 5
    if sc["type"] == "plan_change":
        first = sc["start_day"] + sc["notice_days"]
        return first, first + sc["length_days"] + lead + 5
    return None


def build_world_with_truth(seed: int) -> dict:
    scenarios = all_possible_causes(seed)      # planted scenarios + large normal plan increases
    all_ids = {s["scenario_id"] for s in scenarios}
    world = simulate(seed, scenarios, all_ids)

    # what-if runs: switch off one scenario at a time
    stops_without = {}
    for sc in scenarios:
        w = simulate(seed, scenarios, all_ids - {sc["scenario_id"]})
        stops_without[sc["scenario_id"]] = {(s["day"], s["part_id"]) for s in w["stops"]}

    for s in world["stops"]:
        key = (s["day"], s["part_id"])
        causes = []
        for sc in scenarios:
            win = influence_window(sc, world, s["part_id"])
            vanishes = key not in stops_without[sc["scenario_id"]]
            if vanishes and win and win[0] <= s["day"] <= win[1]:
                causes.append(sc["scenario_id"])
        s["causes"] = causes or ["background"]

    # signals per scenario
    sc_by_id = {s["scenario_id"]: s for s in scenarios}
    for sc in scenarios:
        day, source = first_signal_day(sc, world)
        sc["first_signal_day"], sc["first_signal_source"] = day, source

    # group stop days into events per part
    by_part = defaultdict(list)
    for s in world["stops"]:
        by_part[s["part_id"]].append(s)
    events = []
    for p, rows in by_part.items():
        rows.sort(key=lambda r: (r["day"], r["shift"]))
        current = None
        for r in rows:
            if current and r["day"] - current["last_day"] <= EVENT_GAP_DAYS:
                current["rows"].append(r)
                current["last_day"] = r["day"]
            else:
                current = {"part_id": p, "first_day": r["day"], "last_day": r["day"], "rows": [r]}
                events.append(current)
    for i, e in enumerate(sorted(events, key=lambda e: (e["first_day"], e["part_id"]))):
        causes = sorted({c for r in e["rows"] for c in r["causes"]})
        planted = [c for c in causes if c != "background"]
        signals = [sc_by_id[c]["first_signal_day"] for c in planted if sc_by_id[c]["first_signal_day"] is not None]
        e.update(event_id=f"EV{i + 1:02d}",
                 stop_days=len({r["day"] for r in e["rows"]}),
                 stop_shifts=len(e["rows"]),
                 lost_packs=sum(r["short_packs"] for r in e["rows"]),
                 causes=causes,
                 cause_types=sorted({sc_by_id[c]["type"] for c in planted}) or ["background"],
                 cause_origins=sorted({sc_by_id[c]["origin"] for c in planted}) or ["background"],
                 first_signal_day=min(signals) if signals else None)
        e["warning_possible_days"] = (e["first_day"] - e["first_signal_day"]
                                      if e["first_signal_day"] is not None else None)

    # did each scenario stop the line at all?
    for sc in scenarios:
        sc["caused_stop"] = any(sc["scenario_id"] in e["causes"] for e in events)

    world["scenarios"] = scenarios
    world["events"] = sorted(events, key=lambda e: e["event_id"])
    return world
