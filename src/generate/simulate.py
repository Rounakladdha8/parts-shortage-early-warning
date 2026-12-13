"""The TRUE world: a day-by-day simulation of stock, orders and production.

There is no messiness here. This module answers "what physically happened?".
The messify step later turns it into the imperfect records a plant really has.

Two stock numbers are tracked for every part:
  phys = what is really on the shelves (the line can only build from this)
  sys  = what the plant's inventory system believes
They drift apart when stock is lost without a transaction (wrong_count scenario)
or when a counter makes a mistake. A cycle count finds the gap, and the correction
is posted to the system a few days later (approval lag).

Order of events inside one day:
  1. post approved count corrections      5. cycle counts (end of day)
  2. receive deliveries                   6. plant's ordering rule places POs
  3. planted scenario events              7. end-of-day stock snapshot
  4. production, shift A then shift B
"""
from collections import deque

from . import config as C
from .rand import krng
from .scenarios import sample_background_plan_changes

SH = {"A": 0, "B": 1}


def is_workday(day: int) -> bool:
    return (day % 7) in C.WORKDAYS          # day 0 is a Monday, so day % 7 == weekday


def line_target(p: str) -> int:
    """Line-side bins hold about one day of usage; the rest sits in the warehouse."""
    return C.daily_usage(p)


def split(qty: int, p: str) -> dict:
    line = min(qty, line_target(p))
    return {"LINE": line, "WH": qty - line}


def build_plan(seed, scenarios, enabled):
    """Daily build plan and the clean list of plan changes behind it."""
    plan = {d: (C.BASE_DAILY_PLAN if is_workday(d) else 0) for d in range(-C.WARMUP_DAYS, C.N_DAYS)}
    changes = []

    def apply(change_day, first, length, factor, reason, sid):
        for d in range(first, first + length):
            if d >= C.N_DAYS or not is_workday(d):
                continue
            old = plan[d]
            new = int(round(old * factor))
            plan[d] = new
            changes.append(dict(change_day=change_day, affected_day=d, old_units=old,
                                new_units=new, reason=reason, scenario_id=sid))

    for bg in sample_background_plan_changes(seed):
        apply(bg["change_day"], bg["first_affected_day"], bg["length_days"], bg["factor"], bg["reason"], None)
    for sc in scenarios:
        if sc["type"] == "plan_change" and sc["scenario_id"] in enabled:
            apply(sc["start_day"], sc["start_day"] + sc["notice_days"], sc["length_days"],
                  sc["factor"], "Customer demand increase", sc["scenario_id"])
    return plan, changes


def simulate(seed: int, scenarios: list[dict], enabled: set, expedites: list | None = None) -> dict:
    """Run one world. `enabled` = scenario ids switched on (used for what-if runs).
    `expedites` = extra deliveries [{part_id, day, qty}] (hook for Phase 5)."""
    plan, plan_changes = build_plan(seed, scenarios, enabled)
    active = [s for s in scenarios if s["scenario_id"] in enabled]
    expedites = expedites or []

    # --- starting state: enough stock to ride out the first lead time ----------
    phys, sys_, usage_hist = {}, {}, {}
    for p in C.PART_IDS:
        cal_usage = C.daily_usage(p) * 6 / 7
        start = int(C.safety_stock(p) + cal_usage * (C.PART[p]["lead"] + 7))
        phys[p] = sys_[p] = start
        usage_hist[p] = deque([cal_usage] * C.MRP_USAGE_WINDOW, maxlen=C.MRP_USAGE_WINDOW)

    pos, production, stops, counts, snapshots = [], [], [], [], []
    pending_adj = {p: [] for p in C.PART_IDS}     # (post_day, delta)
    adhoc_count_day = {}                          # part -> day of an extra count after a stop
    late_waiting = {p: [] for p in C.PART_IDS}    # late_supplier scenarios waiting for the next PO
    scenario_log = {s["scenario_id"]: dict(s) for s in active}

    def apply_late(po, sc):
        sid = sc["scenario_id"]
        po["actual_day"] = po["promised_day"] + sc["delay_days"]
        po["scenario_id"] = sid
        r = krng(seed, "late_email", sid)
        if r.random() < sc["email_prob"]:
            lo = max(po["order_day"] + 1, sc["start_day"])
            email_day = max(lo, po["promised_day"] - int(r.integers(1, 8)))
            optimistic = int(r.integers(1, 4)) if r.random() < 0.5 else 0
            po["email"] = dict(kind="delay", day=email_day, stated_day=po["actual_day"] - optimistic,
                               cause=str(r.choice(C.DELAY_CAUSES)))
        else:
            po["email"] = None
        scenario_log[sid].update(po_id=po["po_id"], promised_day=po["promised_day"],
                                 actual_day=po["actual_day"],
                                 email_day=po["email"]["day"] if po["email"] else None)

    def new_po(p, day, qty):
        r = krng(seed, "po", p, day)
        sup = C.PART[p]["supplier_id"]
        promised = day + C.PART[p]["lead"]
        if r.random() < C.SUPPLIER[sup]["true"]:
            delay = 0 if r.random() < 0.85 else -1
        else:
            delay = int(r.choice([1, 2, 3, 4, 6], p=[0.40, 0.25, 0.15, 0.12, 0.08]))
        received = int(round(qty * r.uniform(0.90, 0.98))) if r.random() < 0.04 else qty
        rejected = int(round(received * r.uniform(0.01, 0.08))) if r.random() < 0.03 else 0
        email = None
        u = r.random()
        if (delay >= 2 and u < 0.7) or (delay == 1 and u < 0.2):
            email = dict(kind="delay", day=max(day + 1, promised - int(r.integers(0, 6))),
                         stated_day=max(promised + 1, promised + delay - (int(r.integers(1, 3)) if r.random() < 0.3 else 0)),
                         cause=str(r.choice(C.DELAY_CAUSES)))
        elif delay == -1 and u < 0.3:
            email = dict(kind="pull_in", day=max(day + 1, promised - int(r.integers(1, 4))),
                         stated_day=promised - 1, cause=None)
        elif delay <= 0 and u < 0.12:
            email = dict(kind="confirm", day=max(day + 1, promised - int(r.integers(2, 7))),
                         stated_day=promised, cause=None)
        po = dict(po_id=None, part_id=p, supplier_id=sup, order_day=day, promised_day=promised,
                  actual_day=promised + delay, qty_ordered=qty, qty_received=received,
                  qty_rejected=rejected, carrier=str(r.choice(C.CARRIERS)), base_delay=delay,
                  scenario_id=None, email=email)
        po["po_id"] = f"PO-{10001 + len(pos)}"
        pos.append(po)
        if late_waiting[p]:
            apply_late(po, late_waiting[p].pop(0))
        return po

    for day in range(-C.WARMUP_DAYS, C.N_DAYS):
        # 1. post approved count corrections
        for p in C.PART_IDS:
            for adj in [a for a in pending_adj[p] if a[0] == day]:
                sys_[p] += adj[1]
            pending_adj[p] = [a for a in pending_adj[p] if a[0] > day]

        # 2. deliveries (good qty = received - rejected at incoming inspection)
        for po in pos:
            if po["actual_day"] == day:
                good = po["qty_received"] - po["qty_rejected"]
                phys[po["part_id"]] += good
                sys_[po["part_id"]] += good
        for ex in expedites:
            if ex["day"] == day:
                phys[ex["part_id"]] += ex["qty"]
                sys_[ex["part_id"]] += ex["qty"]

        # 3. planted scenario events that start today
        for sc in active:
            if sc["start_day"] != day:
                continue
            if sc["type"] == "late_supplier":
                p = sc["part_id"]
                cands = sorted([po for po in pos if po["part_id"] == p and po["actual_day"] > day
                                and po["promised_day"] >= day], key=lambda x: x["promised_day"])
                if cands:
                    apply_late(cands[0], sc)
                else:
                    late_waiting[p].append(sc)
            elif sc["type"] == "wrong_count":
                p = sc["part_id"]
                loss = min(int(round(phys[p] * sc["loss_fraction"])), split(phys[p], p)["WH"])
                phys[p] -= loss                       # gone from the shelf, system not told
                r = krng(seed, "wc_note", sc["scenario_id"])
                note_day = day + int(r.integers(1, 6)) if r.random() < sc["note_prob"] else None
                scenario_log[sc["scenario_id"]].update(loss_qty=loss, note_day=note_day)

        # 4. production
        used_today = {p: 0 for p in C.PART_IDS}
        if plan[day] > 0:
            scrap_rate = C.BASE_SCRAP_RATE
            extra = {p: 0.0 for p in C.PART_IDS}       # extra part scrap at the station, per part used
            for sc in active:
                if sc["type"] == "high_scrap" and sc["start_day"] <= day < sc["start_day"] + sc["length_days"]:
                    scrap_rate = sc["pack_scrap_rate"]
                    extra[sc["part_id"]] = sc["part_scrap_rate"]
            for shift in C.SHIFTS:
                planned = plan[day] // 2 + (plan[day] % 2 if shift == "A" else 0)
                r = krng(seed, "equip", day, shift)
                dt_eq = int(r.integers(10, 61)) if r.random() < 0.15 else 0
                eq_reason = str(r.choice(C.EQUIPMENT_REASONS)) if dt_eq else None
                cap = int(round(planned * (1 - dt_eq / C.SHIFT_MINUTES)))
                limits = {p: int(phys[p] // (C.PART[p]["qty"] * (1 + extra[p]))) for p in C.PART_IDS}
                started = max(0, min(cap, min(limits.values())))
                short = sorted([p for p in C.PART_IDS if limits[p] < cap], key=lambda p: limits[p])
                scrap = int(krng(seed, "scrap", day, shift).binomial(started, scrap_rate))
                part_scrap = {}
                for p in C.PART_IDS:
                    use = started * C.PART[p]["qty"]   # scrapped packs used parts too
                    if extra[p] > 0:                    # damaged parts, booked as scrap in the system
                        part_scrap[p] = min(phys[p] - use, int(krng(seed, "pscrap", day, shift).binomial(use, extra[p])))
                        use += part_scrap[p]
                    phys[p] -= use
                    sys_[p] -= use
                    used_today[p] += use
                dt_mat = int(round((cap - started) / planned * C.SHIFT_MINUTES)) if short else 0
                production.append(dict(day=day, shift=shift, planned_units=planned, capacity=cap,
                                       started=started, built_units=started - scrap, scrap_qty=scrap,
                                       equip_downtime=dt_eq, equip_reason=eq_reason,
                                       material_downtime=dt_mat, short_parts=short, scrap_rate=scrap_rate,
                                       part_scrap=part_scrap))
                for p in short:
                    stops.append(dict(day=day, shift=shift, part_id=p,
                                      short_packs=cap - max(0, limits[p])))
                    adhoc_count_day.setdefault(p, day + 1)

        # 5. cycle counts at end of day (scheduled every 14 days, plus one after a stop)
        if is_workday(day):
            for idx, p in enumerate(C.PART_IDS):
                scheduled = (day + idx) % C.COUNT_CYCLE_DAYS == 0
                adhoc = adhoc_count_day.get(p, None) is not None and adhoc_count_day[p] <= day
                if not (scheduled or adhoc) or pending_adj[p]:
                    continue
                adhoc_count_day.pop(p, None)
                r = krng(seed, "count", p, day)
                loc = "WH" if (adhoc or r.random() < 0.8) else "LINE"
                sys_loc, phys_loc = split(sys_[p], p)[loc], split(phys[p], p)[loc]
                counted = max(0, phys_loc + int(round(r.normal(0, 0.004 * max(phys_loc, 1)))))
                counter_error = r.random() < 0.02
                if counter_error:
                    counted = int(round(counted * r.uniform(0.85, 1.15)))
                lag = int(r.integers(2, 6))
                if counted != sys_loc:
                    pending_adj[p].append((day + lag, counted - sys_loc))
                counts.append(dict(day=day, part_id=p, location=loc, system_qty=sys_loc,
                                   physical_qty=phys_loc, counted_qty=counted,
                                   counter_id=f"C{int(r.integers(1, 9)):02d}",
                                   post_day=day + lag, counter_error=counter_error,
                                   reason="after_stop" if adhoc else "cycle"))

        # 6. plant's ordering rule (reorder point on the SYSTEM position)
        for p in C.PART_IDS:
            usage_hist[p].append(used_today[p])
        if is_workday(day):
            for p in C.PART_IDS:
                avg = sum(usage_hist[p]) / len(usage_hist[p])
                open_qty = sum(po["qty_ordered"] for po in pos if po["part_id"] == p and po["actual_day"] > day)
                position = sys_[p] + open_qty
                rop = avg * C.PART[p]["lead"] + C.safety_stock(p)
                if position <= rop:
                    need = rop + avg * C.ORDER_COVER_DAYS - position
                    m = C.PART[p]["multiple"]
                    new_po(p, day, int(max(m, -(-need // m) * m)))

        # 7. snapshot
        if day >= 0:
            for p in C.PART_IDS:
                snapshots.append(dict(day=day, part_id=p, system_qty=sys_[p], physical_qty=phys[p]))

    return dict(pos=pos, production=production, stops=[s for s in stops if s["day"] >= 0],
                counts=[c for c in counts if c["day"] >= 0], snapshots=snapshots,
                plan=plan, plan_changes=plan_changes, scenario_log=scenario_log)
