"""Phase 5: the three alert methods, as of any day, using only what was known by that day.

  basic       system stock is below safety stock right now
  projection  the Phase 3 projection goes below zero within 7 days (overdue orders assumed tomorrow)
  early       the same projection, corrected with evidence:
     1. supplier emails  a delay or early-delivery email moves that order to the emailed date
                         (+ email_buffer_days, because suppliers are often optimistic). An email
                         naming a PO applies only while that PO is open; one without a PO number
                         applies to the part's earliest open order that existed when it was sent
     2. silent lateness  an order past its (emailed or promised) date with no news counts as
                         arriving tomorrow for overdue_grace_days; after that it is not counted
     3. count gaps       a cycle count in the last count_gap_days that differs from the system
                         changes today's stock by the gap (the system is corrected 2-5 days later)
     4. usage running hot  if stock has been falling faster than the plan explains over the last
                         usage_lookback_days (scrap, losses), future use is scaled up by that ratio
     5. missing-stock notes  a note saying a pallet is missing, with no count since, raises an alert
  An alert = adjusted projected stock below zero within 7 days, or rule 5.

Data comes from a Context built once from the database (all tables), and every rule filters to
rows known by the as-of date. Each alert carries the evidence behind it ("why is this flagged?").
"""
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

DEFAULTS = dict(
    overdue_grace_days=2,
    email_buffer_days=0,
    use_emails=True,
    use_count_gaps=True,
    count_gap_days=1,
    use_usage_ratio=True,
    usage_lookback_days=3,
    usage_ratio_min=1.15,
    usage_ratio_max=2.0,
    use_note_alerts=True,
    note_alert_days=5,
)
HORIZON = 7


@dataclass
class Context:
    parts: pd.DataFrame
    email_signals: pd.DataFrame
    note_signals: pd.DataFrame
    counts: pd.DataFrame
    stock_by_day: pd.DataFrame          # part_id, snapshot_date, system_qty (both locations summed)
    receipts: pd.DataFrame              # part_id, actual_date, good_qty
    planned: pd.DataFrame               # prod_date, planned_units (per day)
    qty: dict = field(default_factory=dict)

    @classmethod
    def from_db(cls, con: sqlite3.Connection) -> "Context":
        parts = pd.read_sql("SELECT * FROM parts", con)
        return cls(
            parts=parts,
            email_signals=pd.read_sql("SELECT * FROM email_signals WHERE kind IN ('delay','pull_in') "
                                      "AND new_date IS NOT NULL ORDER BY sent_date, message_id", con),
            note_signals=pd.read_sql("SELECT * FROM note_signals WHERE kind = 'missing_stock'", con),
            counts=pd.read_sql("SELECT part_id, count_date, location, system_qty, counted_qty FROM cycle_counts", con),
            stock_by_day=pd.read_sql("SELECT part_id, snapshot_date, SUM(system_qty) AS system_qty, COUNT(*) AS n "
                                     "FROM inventory_snapshots GROUP BY part_id, snapshot_date", con),
            receipts=pd.read_sql("SELECT part_id, actual_date, COALESCE(qty_received, qty_ordered) "
                                 "- COALESCE(qty_rejected, 0) AS good_qty FROM shipments "
                                 "WHERE actual_date IS NOT NULL", con),
            planned=pd.read_sql("SELECT prod_date, SUM(planned_units) AS planned_units FROM production "
                                "GROUP BY prod_date", con),
            qty=dict(zip(parts["part_id"], parts["qty_per_unit"])),
        )


def iso(d: date) -> str:
    return d.isoformat()


def basic_alerts(base: dict) -> set:
    r = base["risk"]
    return set(r.loc[r["below_safety_now"] == 1, "part_id"])


def projection_alerts(base: dict) -> set:
    r = base["risk"]
    return set(r.loc[r["risk"] == "HIGH", "part_id"])


def early_warning(base: dict, asof: str, ctx: Context, params: dict | None = None,
                  with_projection: bool = False):
    """One row per part: alert (bool), first_short_day, min_balance_7d, evidence (list of sentences).
    with_projection=True also returns the corrected 7-day projection the alert was based on
    (part_id, day, days_ahead, demand, receipts, balance), for display only. The result is the same."""
    p = {**DEFAULTS, **(params or {})}
    d0 = date.fromisoformat(asof)
    evidence = {pid: [] for pid in ctx.parts["part_id"]}

    # ---- 1 + 2: when will each open order really arrive?
    oo = base["open_orders"].copy()
    oo["base_date"] = oo["promised_date"]
    if p["use_emails"]:
        em = ctx.email_signals[ctx.email_signals["sent_date"] <= asof]
        for _, e in em.iterrows():
            if isinstance(e["po_id"], str):         # names a PO: applies only while that PO is open
                idx = oo.index[oo["po_id"] == e["po_id"]]
            else:                                   # no PO number: the part's earliest open order
                cand = oo[(oo["part_id"] == e["part_id"]) &       # that already existed when sent
                          (oo["order_date"] <= e["sent_date"])].sort_values("promised_date")
                idx = cand.index[:1]
            if len(idx) == 0:
                continue
            buf = p["email_buffer_days"] if e["kind"] == "delay" else 0
            new = iso(date.fromisoformat(e["new_date"]) + timedelta(days=buf))
            oo.loc[idx, "base_date"] = new
            for i in idx:
                evidence[oo.at[i, "part_id"]].append(
                    f"{e['message_id']} ({e['sent_date']}): {oo.at[i, 'po_id']} now due {e['new_date']}"
                    + (f" (+{buf} days caution)" if buf else "")
                    + (f", cause: {e['cause_text']}" if isinstance(e["cause_text"], str) else ""))
    tomorrow = iso(d0 + timedelta(days=1))
    expected = []
    for i, o in oo.iterrows():
        if isinstance(o["arrival_flag"], str):      # rule 4: undated arrivals keep the plain treatment
            expected.append(o["expected_date"]); continue
        if o["base_date"] > asof:
            expected.append(o["base_date"]); continue
        late = (d0 - date.fromisoformat(o["base_date"])).days
        if late <= p["overdue_grace_days"]:
            expected.append(tomorrow)
            evidence[o["part_id"]].append(f"{o['po_id']} is {late} day(s) overdue, still counted for tomorrow")
        else:
            expected.append(None)
            evidence[o["part_id"]].append(f"{o['po_id']} is {late} days overdue with no news: not counted")
    oo["adj_date"] = expected
    receipts = oo.dropna(subset=["adj_date"]).groupby(["part_id", "adj_date"])["qty"].sum()

    # ---- 3: count gaps not yet corrected in the system
    stock = base["risk"].set_index("part_id")["stock_now"].astype(float).copy()
    if p["use_count_gaps"]:
        lo = iso(d0 - timedelta(days=p["count_gap_days"]))
        c = ctx.counts[(ctx.counts["count_date"] >= lo) & (ctx.counts["count_date"] <= asof)]
        for _, r in c.iterrows():
            gap = r["counted_qty"] - r["system_qty"]
            if gap != 0:
                stock[r["part_id"]] += gap
                evidence[r["part_id"]].append(f"count on {r['count_date']} at {r['location']}: "
                                              f"{r['counted_qty']} found vs {r['system_qty']} in system ({gap:+d})")

    # ---- 4: usage running hotter than the plan explains
    ratio = pd.Series(1.0, index=stock.index)
    if p["use_usage_ratio"]:
        start = iso(d0 - timedelta(days=p["usage_lookback_days"]))
        sb = ctx.stock_by_day[(ctx.stock_by_day["n"] == 2) & ctx.stock_by_day["snapshot_date"].isin([start, asof])]
        sb = sb.pivot(index="part_id", columns="snapshot_date", values="system_qty")
        rc = ctx.receipts[(ctx.receipts["actual_date"] > start) & (ctx.receipts["actual_date"] <= asof)]
        rc = rc.groupby("part_id")["good_qty"].sum()
        packs = ctx.planned[(ctx.planned["prod_date"] > start) & (ctx.planned["prod_date"] <= asof)]["planned_units"].sum()
        if start in sb.columns and asof in sb.columns and packs > 0:
            for pid in sb.index:
                plan_use = packs * ctx.qty[pid]
                used = sb.at[pid, start] - sb.at[pid, asof] + rc.get(pid, 0)
                r = used / plan_use if plan_use else 1.0
                if r >= p["usage_ratio_min"]:
                    ratio[pid] = min(r, p["usage_ratio_max"])
                    evidence[pid].append(f"stock fell {r:.2f}x faster than the plan over the last "
                                         f"{p['usage_lookback_days']} days (scrap or loss?)")

    # ---- recompute the 7-day balance with the corrections
    proj = base["projection"][["part_id", "day", "days_ahead", "demand"]].copy()
    proj = proj[proj["days_ahead"] <= HORIZON]
    proj["demand"] = proj["demand"] * proj["part_id"].map(ratio)
    proj["receipts"] = [receipts.get((a, b), 0) for a, b in zip(proj["part_id"], proj["day"])]
    proj["flow"] = proj["receipts"] - proj["demand"]
    proj["balance"] = proj["part_id"].map(stock) + proj.groupby("part_id")["flow"].cumsum()

    out = []
    for pid, g in proj.groupby("part_id"):
        short = g[g["balance"] < 0]
        out.append(dict(part_id=pid, alert=len(short) > 0,
                        first_short_day=short["day"].iloc[0] if len(short) else None,
                        min_balance_7d=round(g["balance"].min()), evidence=evidence[pid]))
    res = pd.DataFrame(out).set_index("part_id")

    # ---- 5: missing-stock notes with no count since
    if p["use_note_alerts"]:
        lo = iso(d0 - timedelta(days=p["note_alert_days"]))
        notes = ctx.note_signals[(ctx.note_signals["note_date"] >= lo) & (ctx.note_signals["note_date"] <= asof)]
        for _, n in notes.dropna(subset=["part_id"]).iterrows():
            counted = ((ctx.counts["part_id"] == n["part_id"]) & (ctx.counts["count_date"] > n["note_date"])
                       & (ctx.counts["count_date"] <= asof)).any()
            if not counted:
                res.at[n["part_id"], "alert"] = True
                res.at[n["part_id"], "evidence"] = res.at[n["part_id"], "evidence"] + [
                    f"{n['note_id']} ({n['note_date']}): pallet reported missing, not counted since"]
    for pid in res.index[res["alert"] & res["first_short_day"].notna()]:
        res.at[pid, "evidence"] = [f"adjusted projection goes below zero on {res.at[pid, 'first_short_day']}"] \
                                  + res.at[pid, "evidence"]
    if with_projection:
        return res.reset_index(), proj[["part_id", "day", "days_ahead", "demand", "receipts", "balance"]].copy()
    return res.reset_index()
