"""Free text: supplier emails and shift notes.

Each function returns (text_file_content, truth_rows). The truth rows say what each
message REALLY means (part, new date, cause). They go to the answers folder, so
Phase 4 can measure how well the extraction works without the extractor seeing them.
"""
from datetime import date, timedelta

from . import config as C
from .rand import krng

SEP = "=" * 60


def to_date(day: int) -> date:
    return C.START_DATE + timedelta(days=day)


def human_date(d: date, region: str, r) -> str:
    """How a person would write a date in an email. Some omit the year on purpose."""
    if region == "Europe":
        styles = [d.strftime("%d.%m.%Y"), f"{d.day} {d.strftime('%B %Y')}", d.strftime("%d.%m.")]
    elif region == "North America":
        styles = [d.strftime("%m/%d/%Y"), f"{d.strftime('%B')} {d.day}", f"{d.strftime('%a %b')} {d.day}"]
    else:
        styles = [d.isoformat(), f"{d.day}-{d.strftime('%b')}", f"{d.strftime('%b')} {d.day}, {d.year}"]
    return str(r.choice(styles))


def header_date(d: date, r) -> str:
    hh, mm = int(r.integers(6, 19)), int(r.integers(0, 60))
    styles = [f"{d.strftime('%a, %d %b %Y')} {hh:02d}:{mm:02d}:00 -0800",
              f"{d.isoformat()} {hh:02d}:{mm:02d}",
              f"{d.strftime('%m/%d/%Y')} {(hh - 1) % 12 + 1}:{mm:02d} {'AM' if hh < 12 else 'PM'}"]
    return str(r.choice(styles))


def alias(part_id: str, r) -> str:
    return str(r.choice([C.PART[part_id]["name"]] + C.PART[part_id]["aliases"]))


def render_emails(seed: int, world: dict) -> tuple[str, list[dict]]:
    r = krng(seed, "emails")
    msgs = []
    # 1) emails tied to purchase orders (delay / pull-in / confirmation)
    for po in world["pos"]:
        e = po.get("email")
        if not e or not (0 <= e["day"] < C.N_DAYS):
            continue
        sup = C.SUPPLIER[po["supplier_id"]]
        name, po_id = alias(po["part_id"], r), po["po_id"]
        old_s = human_date(to_date(po["promised_day"]), sup["region"], r)
        new_s = human_date(to_date(e["stated_day"]), sup["region"], r)
        mention_po = r.random() < 0.7
        ref = po_id if mention_po else f"our {name} shipment"
        if e["kind"] == "delay":
            subject = str(r.choice([f"Delivery update {po_id}" if mention_po else "Delivery update",
                                    f"RE: {po_id} - revised ship date" if mention_po else "RE: revised ship date",
                                    f"Delay notice - {name}", "URGENT: schedule change"]))
            body = str(r.choice([
                f"Hi team,\n\nDue to {e['cause']}, {ref} ({po['qty_ordered']} pcs {name}) will now arrive on {new_s} instead of {old_s}.\n\nApologies for the trouble.",
                f"Hello,\nUnfortunately we have {e['cause']}. The {name} for {ref} is pushed to {new_s}. Please plan accordingly.",
                f"Quick heads-up: {ref} slips about {e['stated_day'] - po['promised_day']} days ({e['cause']}). New ETA {new_s}.",
                f"Dear buyer,\nWe regret to inform you that {ref} cannot ship as planned because of {e['cause']}.\nRevised delivery: {new_s}.",
            ]))
            if r.random() < 0.25:   # quoted reply chain containing the OLD date (a trap for simple rules)
                body += f"\n\n> On {old_s}, buyer@packplant.example wrote:\n> Please confirm {po_id} delivers on {old_s}."
        elif e["kind"] == "pull_in":
            subject = f"Early delivery {po_id}" if mention_po else f"Good news - {name}"
            body = f"Hi,\nGood news: we can deliver {ref} one day early, on {new_s}."
        else:
            subject = f"Confirmation {po_id}" if mention_po else f"Order confirmation - {name}"
            body = f"Hello,\nConfirming {ref} is on schedule for {new_s}. No changes."
        msgs.append(dict(day=e["day"], sup=po["supplier_id"], subject=subject, body=body,
                         truth=dict(kind=e["kind"], po_id=po_id, part_id=po["part_id"],
                                    mentions_po=mention_po,
                                    stated_new_date=to_date(e["stated_day"]).isoformat(),
                                    cause=e["cause"] or "",
                                    true_actual_date=to_date(po["actual_day"]).isoformat(),
                                    from_scenario=po["scenario_id"] or "")))
    # 2) noise: invoices, holiday notices, price letters (no date change)
    for i in range(30):
        sid = str(r.choice([s[0] for s in C.SUPPLIERS]))
        sup = C.SUPPLIER[sid]
        day = int(r.integers(0, C.N_DAYS))
        kind = str(r.choice(["invoice", "holiday", "price"]))
        if kind == "invoice":
            subject, body = f"Invoice INV-{int(r.integers(50000, 99999))}", "Please find our invoice attached. Payment terms net 30."
        elif kind == "holiday":
            d1 = to_date(day + int(r.integers(5, 20)))
            subject = "Plant holiday notice"
            body = (f"Our plant will be closed on {human_date(d1, sup['region'], r)} for a public holiday. "
                    "Shipments already confirmed are not affected.")
        else:
            subject, body = "Price adjustment", f"Please note a {int(r.integers(2, 6))}% price increase on new orders from next quarter."
        msgs.append(dict(day=day, sup=sid, subject=subject, body=body,
                         truth=dict(kind=kind, po_id="", part_id="", mentions_po=False,
                                    stated_new_date="", cause="", true_actual_date="", from_scenario="")))

    msgs.sort(key=lambda m: (m["day"], m["sup"], m["subject"]))
    blocks, truth = [], []
    for i, m in enumerate(msgs):
        mid = f"MSG-{i + 1:04d}"
        sup = C.SUPPLIER[m["sup"]]
        sender = str(r.choice(["logistics", "orders", "a.marsh", "k.ito", "supplychain"]))
        blocks.append(f"{SEP}\nMessage-ID: {mid}\nDate: {header_date(to_date(m['day']), r)}\n"
                      f"From: {sender}@{sup['domain']}\nTo: buyer@packplant.example\n"
                      f"Subject: {m['subject']}\n\n{m['body']}\n\n-- \n{sup['name']}\n")
        truth.append(dict(email_id=mid, sent_date=to_date(m["day"]).isoformat(), supplier_id=m["sup"], **m["truth"]))
    return "\n".join(blocks), truth


def render_notes(seed: int, world: dict) -> tuple[str, list[dict]]:
    r = krng(seed, "notes")
    wc_note_days = {log["note_day"]: log for log in world["scenario_log"].values()
                    if log["type"] == "wrong_count" and log.get("note_day") is not None}
    plan_heads_up = {}
    for sc in world["scenarios"]:
        if sc["type"] == "plan_change" and r.random() < 0.6:
            new = int(round(C.BASE_DAILY_PLAN * sc["factor"]))
            plan_heads_up[sc["start_day"] + int(r.integers(0, 3))] = (new, sc["start_day"] + sc["notice_days"])
    blocks, truth = [], []
    for row in world["production"]:
        day, shift = row["day"], row["shift"]
        if day < 0 or r.random() < 0.10:          # about 1 in 10 shifts has no note
            continue
        lines, kinds = [], []
        if row["material_downtime"] > 0:
            p = row["short_parts"][0]
            lines.append(str(r.choice([f"Line down ~{row['material_downtime']} min waiting on {alias(p, r)}.",
                                       f"Ran out of {alias(p, r)}, lost {row['material_downtime']} min.",
                                       f"No {alias(p, r)} at line side, stopped."])))
            kinds.append(("shortage", p))
        if row["equip_downtime"] > 0:
            lines.append(f"{row['equip_reason']}, lost about {row['equip_downtime']} min.")
            kinds.append(("equipment", ""))
        for p, n in row.get("part_scrap", {}).items():
            if n > 0:
                defect = str(r.choice(["cracked on install", "bent tabs", "damaged in handling", "out of tolerance"]))
                lines.append(f"Scrapping a lot of {alias(p, r)} at the station (~{n}), {defect}.")
                kinds.append(("part_scrap", p))
        if row["scrap_qty"] >= 3:
            lines.append(f"{row['scrap_qty']} packs failed EOL test.")
            kinds.append(("pack_scrap", ""))
        if shift == "A" and day in wc_note_days:
            p = wc_note_days[day]["part_id"]
            lines.append(f"Material handler could not find a pallet of {alias(p, r)} in the warehouse. System still shows stock.")
            kinds.append(("missing_stock", p))
        if shift == "A" and day in plan_heads_up:
            new, first = plan_heads_up[day]
            lines.append(f"Scheduler says plan goes up to ~{new}/day from {to_date(first).strftime('%b %d')}.")
            kinds.append(("plan_heads_up", ""))
        if r.random() < 0.03:                      # false alarm: someone thinks a bin looks low
            p = str(r.choice(C.PART_IDS))
            lines.append(f"{alias(p, r)} bin looked low at line side, asked WH to check.")
            kinds.append(("looks_low", p))
        if not lines:
            lines.append(str(r.choice(["Ran to plan.", "No issues.", f"Built {row['built_units']} of {row['planned_units']}.",
                                       "Normal shift.", "Quiet shift, all good."])))
            kinds.append(("normal", ""))
        d = to_date(day)
        dstr = str(r.choice([d.isoformat(), d.strftime("%m/%d/%Y"), d.strftime("%d-%b-%Y")]))
        sup = C.SUPERVISORS[(day // 7 + (0 if shift == "A" else 2)) % len(C.SUPERVISORS)]
        note_id = f"N-{len(blocks) + 1:04d}"
        blocks.append(f"[{note_id}] {dstr} | Shift {shift} | {sup}\n" + " ".join(lines) + "\n")
        for k, p in kinds:
            truth.append(dict(note_id=note_id, date=d.isoformat(), shift=shift, kind=k, part_id=p))
    return "\n".join(blocks), truth
