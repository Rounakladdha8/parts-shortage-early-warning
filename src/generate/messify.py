"""Turn the clean, true world into the MESSY records a plant really has.

Every deliberate defect is written to a mess log (answers folder only), so Phase 2
can check its cleaning against it later, without the cleaner ever reading it.

Kinds of mess:
  - part ids typed in different ways (P004, P-004, p004, " P004 ", or a name)
  - mixed date formats (ISO, US mm/dd/yyyy, dd-Mon-yyyy, European dd.mm.yyyy, yyyy/mm/dd)
  - duplicate scans and duplicate rows
  - missing values
  - impossible values (negative qty, 99999 typos, delivered before ordered, unknown part)
"""
from datetime import timedelta

import numpy as np
import pandas as pd

from . import config as C
from .rand import krng
from .simulate import split


def d2(day):
    return C.START_DATE + timedelta(days=int(day))


def fmt_date(day, style):
    d = d2(day)
    return {"iso": d.isoformat(), "us": d.strftime("%m/%d/%Y"), "mon": d.strftime("%d-%b-%Y"),
            "eu": d.strftime("%d.%m.%Y"), "slash": d.strftime("%Y/%m/%d")}[style]


def fmt_ts(day, seconds, style):
    d = pd.Timestamp(d2(day)) + pd.Timedelta(seconds=int(seconds))
    return {"iso_ts": d.strftime("%Y-%m-%d %H:%M:%S"), "iso_t": d.strftime("%Y-%m-%dT%H:%M:%S"),
            "us_ts": d.strftime("%m/%d/%Y %I:%M %p")}[style]


def part_ref(p, r, allow_names=True):
    u = r.random()
    if u < 0.82:
        return p
    if u < 0.89:
        return f"{p[0]}-{p[1:]}"
    if u < 0.93:
        return p.lower()
    if u < 0.97 or not allow_names:
        return f" {p} "
    return str(r.choice([C.PART[p]["name"].upper()] + C.PART[p]["aliases"]))


def fmt_qty(q, r):
    if q is None or (isinstance(q, float) and np.isnan(q)):
        return ""
    q = int(q)
    u = r.random()
    if abs(q) >= 1000 and u < 0.05:
        return f"{q:,}"
    if u < 0.07:
        return f"{q} pcs"
    return str(q)


class MessLog:
    def __init__(self):
        self.rows = []

    def add(self, table, row_key, issue, detail=""):
        self.rows.append(dict(table=table, row_key=row_key, issue=issue, detail=detail))


# --------------------------------------------------------------------------- tables
def parts_table(seed, log):
    r = krng(seed, "mess", "parts")
    rows = []
    for p in C.PART_IDS:
        P = C.PART[p]
        rows.append(dict(part_id=p, name=P["name"], supplier_id=P["supplier_id"], unit_cost=P["unit_cost"],
                         qty_per_unit=P["qty"], lead_time_days=P["lead"], safety_stock=C.safety_stock(p),
                         order_multiple=P["multiple"],
                         single_source=str(r.choice(["Y", "yes", "TRUE"] if P["single"] else ["N", "no", "FALSE"]))))
    df = pd.DataFrame(rows).astype(object)
    i = int(r.integers(0, 20)); df.loc[i, "name"] = df.loc[i, "name"] + "  "; log.add("parts", df.loc[i, "part_id"], "trailing_spaces")
    i = int(r.integers(0, 20)); df.loc[i, "name"] = df.loc[i, "name"].lower(); log.add("parts", df.loc[i, "part_id"], "lowercase_name")
    i = int(r.integers(0, 20)); df.loc[i, "unit_cost"] = ""; log.add("parts", df.loc[i, "part_id"], "missing_unit_cost")
    i = int(r.integers(0, 20)); df.loc[i, "lead_time_days"] = f"{df.loc[i, 'lead_time_days']} days"; log.add("parts", df.loc[i, "part_id"], "text_in_number", "lead_time_days")
    dup = df.loc[8].copy(); dup["name"] = dup["name"] + " (TIM)"
    df = pd.concat([df, dup.to_frame().T], ignore_index=True); log.add("parts", dup["part_id"], "duplicate_part_row", "name differs")
    return df


def suppliers_table(seed, log):
    r = krng(seed, "mess", "suppliers")
    rows = [dict(supplier_id=s, name=v["name"], region=v["region"], on_time_rate=v["stated"]) for s, v in C.SUPPLIER.items()]
    df = pd.DataFrame(rows).astype(object)
    for i in r.choice(len(df), 3, replace=False):
        df.loc[i, "on_time_rate"] = f"{int(round(df.loc[i, 'on_time_rate'] * 100))}%"; log.add("suppliers", df.loc[i, "supplier_id"], "percent_string")
    df.loc[3, "region"] = "europe"; log.add("suppliers", "S04", "lowercase_region")
    df.loc[6, "region"] = ""; log.add("suppliers", "S07", "missing_region")
    dup = df.loc[5].copy(); dup["supplier_id"] = "s06 "
    df = pd.concat([df, dup.to_frame().T], ignore_index=True); log.add("suppliers", "s06 ", "duplicate_supplier_id_format")
    return df


def shipments_table(seed, world, log):
    r = krng(seed, "mess", "shipments")
    E = C.N_DAYS - 1                                     # data extracted at the end of day 179
    rows = []
    for po in world["pos"]:
        region = C.SUPPLIER[po["supplier_id"]]["region"]
        if region == "Europe" and r.random() < 0.6:
            style = "eu"
        else:
            style = str(r.choice(["iso", "us", "mon", "slash"], p=[0.55, 0.25, 0.15, 0.05]))
        received = po["actual_day"] <= E
        partial = received and po["qty_received"] < po["qty_ordered"]
        if not received:
            status = str(r.choice(["Open", "In Transit", "OPEN"]))
        elif partial:
            status = str(r.choice(["Partial", "Closed - short"]))
        else:
            status = str(r.choice(["Received", "RECEIVED", "rcvd", "Closed"], p=[0.6, 0.15, 0.15, 0.1]))
        rows.append(dict(
            po_id=po["po_id"], part_id=part_ref(po["part_id"], r),
            order_date=fmt_date(po["order_day"], style), promised_date=fmt_date(po["promised_day"], style),
            actual_date=fmt_date(po["actual_day"], style) if received else "",
            qty_ordered=fmt_qty(po["qty_ordered"], r),
            qty_received=fmt_qty(po["qty_received"], r) if received else "",
            qty_rejected=("" if (po["qty_rejected"] == 0 and r.random() < 0.3) else str(po["qty_rejected"])) if received else "",
            carrier="" if r.random() < 0.05 else po["carrier"], status=status))
    df = pd.DataFrame(rows).astype(object)
    if len(df) < 20:
        return df

    def pick(n, cond=None):
        idx = df.index if cond is None else df.index[cond]
        return [int(i) for i in r.choice(idx, n, replace=False)]

    got = df["actual_date"] != ""
    for i in pick(2):
        df.loc[i, "qty_ordered"] = "-" + str(df.loc[i, "qty_ordered"]).replace(",", "").replace(" pcs", "")
        log.add("shipments", df.loc[i, "po_id"], "negative_qty")
    for i in pick(2, got):
        po = world["pos"][i]
        df.loc[i, "actual_date"] = fmt_date(po["order_day"] - 3, "iso")
        log.add("shipments", df.loc[i, "po_id"], "received_before_ordered")
    for i in pick(1):
        df.loc[i, "part_id"] = "P099"; log.add("shipments", df.loc[i, "po_id"], "unknown_part")
    for i in pick(2, got):
        df.loc[i, "actual_date"] = ""; df.loc[i, "status"] = "Received"
        log.add("shipments", df.loc[i, "po_id"], "received_without_date")
    for i in pick(1, got):
        q = str(df.loc[i, "qty_received"]).replace(",", "").replace(" pcs", "")
        df.loc[i, "qty_received"] = q + "0"; log.add("shipments", df.loc[i, "po_id"], "qty_typo_x10")
    dups = pick(max(2, len(df) // 50))
    for i in dups:
        log.add("shipments", df.loc[i, "po_id"], "exact_duplicate")
    df = pd.concat([df, df.loc[dups]], ignore_index=True)
    return df.sort_values("po_id", kind="stable").reset_index(drop=True)


def inv_key(df, i):
    return f"{df.loc[i, 'timestamp']}|{df.loc[i, 'part_id']}|{df.loc[i, 'location']}"


def prod_key(df, i):
    return f"{df.loc[i, 'date']}|{df.loc[i, 'shift']}"


LOC_NAMES = {"WH": ["WH-MAIN", "WH-MAIN", "WH-MAIN", "WH MAIN", "Warehouse"],
             "LINE": ["LINESIDE-1", "LINESIDE-1", "LINESIDE-1", "Line Side 1", "LS1"]}


def inventory_table(seed, world, log):
    r = krng(seed, "mess", "inventory")
    rows = []
    # daily automatic snapshots of the SYSTEM quantity (no physical count)
    for s in world["snapshots"]:
        for loc in ("WH", "LINE"):
            style = str(r.choice(["iso_ts", "iso_t", "us_ts"], p=[0.7, 0.2, 0.1]))
            rows.append(dict(timestamp=fmt_ts(s["day"], 23 * 3600 + 50 * 60 + int(r.integers(0, 540)), style),
                             part_id=part_ref(s["part_id"], r, allow_names=False),
                             location=str(r.choice(LOC_NAMES[loc])),
                             system_qty=str(split(s["system_qty"], s["part_id"])[loc]),
                             counted_qty="", counter_id=str(r.choice(["AUTO", ""], p=[0.8, 0.2])),
                             _kind="snapshot", _day=s["day"]))
    # cycle counts (people), end of day before the snapshot
    for c in world["counts"]:
        style = str(r.choice(["iso_ts", "iso_t", "us_ts"], p=[0.7, 0.2, 0.1]))
        rows.append(dict(timestamp=fmt_ts(c["day"], int(r.integers(21 * 3600, 22 * 3600 + 1800)), style),
                         part_id=part_ref(c["part_id"], r, allow_names=False),
                         location=str(r.choice(LOC_NAMES[c["location"]])),
                         system_qty=str(c["system_qty"]), counted_qty=str(c["counted_qty"]),
                         counter_id="" if r.random() < 0.05 else c["counter_id"], _kind="count", _day=c["day"]))
    df = pd.DataFrame(rows).astype(object)
    snaps = df.index[df["_kind"] == "snapshot"]
    cnts = df.index[df["_kind"] == "count"]
    for i in r.choice(snaps, max(1, len(snaps) // 200), replace=False):
        df.loc[i, "system_qty"] = ""; log.add("inventory_counts", inv_key(df, i), "missing_system_qty")
    for i in r.choice(snaps, 2, replace=False):
        df.loc[i, "system_qty"] = "99999"; log.add("inventory_counts", inv_key(df, i), "qty_typo_99999")
    i = int(r.choice(cnts)); df.loc[i, "counted_qty"] = "-" + df.loc[i, "counted_qty"]; log.add("inventory_counts", inv_key(df, i), "negative_count")
    # duplicate scans: the same scan sent twice a few seconds apart
    dup_idx = list(r.choice(snaps, len(snaps) * 3 // 100, replace=False)) + list(r.choice(cnts, max(1, len(cnts) // 100), replace=False))
    dups = df.loc[dup_idx].copy()
    for i in dup_idx:
        log.add("inventory_counts", inv_key(df, i), "duplicate_scan")
    df = pd.concat([df, dups], ignore_index=True)
    df = df.sort_values(["_day", "_kind"], kind="stable").reset_index(drop=True)
    return df.drop(columns=["_kind", "_day"])


def production_table(seed, world, log):
    r = krng(seed, "mess", "production")
    rows = []
    for row in world["production"]:
        if row["day"] < 0:
            continue
        style = str(r.choice(["iso", "us", "mon"], p=[0.6, 0.3, 0.1]))
        dt = row["equip_downtime"] + row["material_downtime"]
        if row["material_downtime"] > 0:
            name = str(r.choice([C.PART[row["short_parts"][0]]["name"]] + C.PART[row["short_parts"][0]]["aliases"]))
            reason = str(r.choice([f"Material shortage - {name}", f"MATL SHORT {name.upper()}", f"Waiting on parts: {name}"]))
        elif row["equip_downtime"] > 0:
            reason = str(r.choice([row["equip_reason"], row["equip_reason"].upper(), row["equip_reason"].lower()]))
        else:
            reason = str(r.choice(["", "", "", "None", "-"]))
        shift = str(r.choice([row["shift"], row["shift"].lower(), f"Shift {row['shift']}", "1" if row["shift"] == "A" else "2"],
                             p=[0.7, 0.1, 0.1, 0.1]))
        rows.append(dict(date=fmt_date(row["day"], style), shift=shift, planned_units=str(row["planned_units"]),
                         built_units=str(row["built_units"]),
                         downtime_min="" if (dt == 0 and r.random() < 0.5) else str(dt),
                         scrap_qty="" if r.random() < 0.02 else str(row["scrap_qty"]), stop_reason=reason))
    df = pd.DataFrame(rows).astype(object)
    for i in r.choice(len(df), max(1, len(df) * 15 // 1000), replace=False):
        df.loc[i, "built_units"] = ""; log.add("production", prod_key(df, i), "missing_built_units")
    i = int(r.integers(0, len(df))); df.loc[i, "built_units"] = str(int(df.loc[i, "planned_units"]) * 10)
    log.add("production", prod_key(df, i), "built_above_planned_typo")
    # exact duplicate rows + two re-entries where a later row corrects an earlier one
    dup_idx = [int(i) for i in r.choice(len(df), max(2, len(df) // 100), replace=False)]
    for i in dup_idx:
        log.add("production", prod_key(df, i), "exact_duplicate")
    fixes = []
    for i in r.choice(len(df), 2, replace=False):
        f = df.loc[int(i)].copy()
        if f["built_units"] not in ("",):
            df.loc[int(i), "built_units"] = str(max(0, int(f["built_units"]) - int(r.integers(5, 15))))
            log.add("production", prod_key(df, int(i)), "corrected_reentry", "later row is the correct one")
            fixes.append(f)
    df = pd.concat([df, df.loc[dup_idx], pd.DataFrame(fixes)], ignore_index=True)
    return df


def plan_changes_table(seed, world, log):
    r = krng(seed, "mess", "plan_changes")
    rows = []
    for c in world["plan_changes"]:
        style = str(r.choice(["iso", "us", "mon"], p=[0.6, 0.3, 0.1]))
        rows.append(dict(change_date=fmt_date(c["change_day"], style), affected_date=fmt_date(c["affected_day"], style),
                         old_units=str(c["old_units"]), new_units=str(c["new_units"]),
                         reason="" if r.random() < 0.10 else c["reason"]))
    df = pd.DataFrame(rows).astype(object)
    dup_idx = [int(i) for i in r.choice(len(df), min(3, len(df)), replace=False)]
    for i in dup_idx:
        log.add("plan_changes", f"{df.loc[i, 'change_date']}|{df.loc[i, 'affected_date']}", "exact_duplicate")
    return pd.concat([df, df.loc[dup_idx]], ignore_index=True)
