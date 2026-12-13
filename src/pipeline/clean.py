"""Phase 2: clean data/raw/ into one SQLite database, logging every fix and every rejected row.

    python -m src.pipeline.clean                       # data/raw -> data/clean/plant.sqlite

Reads ONLY data/raw/ and reference/part_aliases.csv (see docs/project_rules.md).

Principle
  * REJECT a row when a key field cannot be trusted (unknown part, unreadable or missing key
    date, missing/invalid key quantity) or when it is a duplicate. It goes to rejected_rows.
  * Otherwise KEEP the row, fix what can be fixed safely (formats, spellings, units) and set an
    impossible non-key value to NULL. Every changed value goes to cleaning_log.
  * Never invent a value. Blank means 0 only where the data dictionary says so
    (downtime_min, qty_rejected on a received PO).
Fixes are recorded per row and only kept if the row survives, so the log never describes
rows that were rejected.
"""
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import pandas as pd

from .parts_lookup import ALIAS_FILE, PartResolver, load_aliases, tidy

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw"
DB_PATH = ROOT / "data" / "clean" / "plant.sqlite"
SCHEMA = Path(__file__).with_name("schema.sql")

DATE_FORMATS = [("%Y-%m-%d", "iso"), ("%Y/%m/%d", "ymd_slash"), ("%m/%d/%Y", "us_mdy"),
                ("%d-%b-%Y", "dd_mon_yyyy"), ("%d.%m.%Y", "european_dmy")]
TS_FORMATS = [("%Y-%m-%d %H:%M:%S", "iso"), ("%Y-%m-%dT%H:%M:%S", "iso_t"), ("%m/%d/%Y %I:%M %p", "us_12h")]
EMAIL_TS_FORMATS = [("%a, %d %b %Y %H:%M:%S %z", "rfc"), ("%Y-%m-%d %H:%M", "iso"), ("%m/%d/%Y %I:%M %p", "us_12h")]

STATUS = {"received": "Received", "rcvd": "Received", "closed": "Received",
          "partial": "Partial", "closed - short": "Partial",
          "open": "Open", "in transit": "Open"}
SHIFT = {"a": "A", "shift a": "A", "1": "A", "b": "B", "shift b": "B", "2": "B"}
LOCATION = {"whmain": "WH-MAIN", "warehouse": "WH-MAIN", "lineside1": "LINESIDE-1", "ls1": "LINESIDE-1"}
BOOL = {"y": 1, "yes": 1, "true": 1, "n": 0, "no": 0, "false": 0}
STOP_MATERIAL = re.compile(r"^(?:material shortage\s*-\s*|matl short\s+|waiting on parts:\s*)(.+)$", re.I)


# ------------------------------------------------------------------------- small parsers
def parse_date(s):
    s = str(s).strip()
    for fmt, name in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat(), name
        except ValueError:
            pass
    return None, "unparseable"


def parse_ts(s, formats=TS_FORMATS):
    s = str(s).strip()
    for fmt, name in formats:
        try:
            dt = datetime.strptime(s, fmt)
            return dt.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S"), name
        except ValueError:
            pass
    return None, "unparseable"


def parse_int(s):
    """Return (value, rule). rule is None when the text was already a clean integer."""
    s = str(s).strip()
    if s == "":
        return None, "missing"
    if re.fullmatch(r"-?\d+", s):
        return int(s), None
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+", s):
        return int(s.replace(",", "")), "qty_thousands_separator"
    m = re.fullmatch(r"(-?\d+)\s*[A-Za-z][A-Za-z ]*", s)
    if m:
        return int(m.group(1)), "number_with_text"
    return None, "unparseable"


def canonical_spelling(values):
    """Map each tidied value to its most common original spelling (e.g. 'europe' -> 'Europe')."""
    s = pd.Series([v.strip() for v in values if str(v).strip()])
    out = {}
    for t, grp in s.groupby(s.map(tidy)):
        out[t] = grp.value_counts().index[0]
    return out


def is_all_nines(v) -> bool:
    return v is not None and abs(v) >= 9999 and set(str(abs(v))) == {"9"}


# ------------------------------------------------------------------------- logging
class Log:
    def __init__(self):
        self.fixes, self.rejects = [], []

    def reject(self, table, src, reason, raw: dict):
        self.rejects.append(dict(table_name=table, source_row=str(src), reason=reason,
                                 raw_values=json.dumps(raw, ensure_ascii=False)))


class RowFixes:
    """Collects the fixes for one row; they are only added to the log if the row is kept."""
    def __init__(self, table, src):
        self.table, self.src, self.items = table, str(src), []

    def add(self, column, rule, old, new):
        self.items.append(dict(table_name=self.table, source_row=self.src, column_name=column, rule=rule,
                               old_value=None if old is None else str(old),
                               new_value=None if new is None else str(new)))

    def commit(self, log):
        log.fixes.extend(self.items)


def date_field(fx, col, raw):
    val, style = parse_date(raw)
    if val and style != "iso":
        fx.add(col, f"date_format_{style}", raw, val)
    return val


def read_raw(raw_dir, name):
    df = pd.read_csv(raw_dir / f"{name}.csv", dtype=str, keep_default_na=False)
    df.index = df.index + 2                         # = line number in the file (header is line 1)
    return df


# ------------------------------------------------------------------------- tables
def clean_parts(raw, log):
    rows, seen = [], set()
    for src, r in raw.iterrows():
        fx = RowFixes("parts", src)
        pid = tidy(r["part_id"]).upper()
        if pid in seen:
            log.reject("parts", src, "duplicate part_id (first row kept)", r.to_dict()); continue
        name = re.sub(r"\s+", " ", r["name"]).strip()
        if name != r["name"]:
            fx.add("name", "extra_whitespace", r["name"], name)
        if name == name.lower():
            fx.add("name", "lowercase_name_title_cased", name, name.title()); name = name.title()
        cost = r["unit_cost"].strip()
        if cost == "":
            fx.add("unit_cost", "missing_kept_null", "", None); cost = None
        nums = {}
        for col in ("qty_per_unit", "lead_time_days", "safety_stock", "order_multiple"):
            v, rule = parse_int(r[col])
            if v is None or v <= 0:
                nums = None; break
            if rule:
                fx.add(col, rule, r[col], v)
            nums[col] = v
        flag = BOOL.get(tidy(r["single_source"]))
        if nums is None or flag is None:
            log.reject("parts", src, "invalid number or single_source", r.to_dict()); continue
        if r["single_source"] not in ("TRUE", "FALSE"):
            fx.add("single_source", "boolean_text", r["single_source"], flag)
        seen.add(pid)
        rows.append(dict(part_id=pid, name=name, supplier_id=tidy(r["supplier_id"]).upper(),
                         unit_cost=None if cost is None else float(cost), single_source=flag,
                         source_row=src, **nums))
        fx.commit(log)
    return pd.DataFrame(rows)


def clean_suppliers(raw, log):
    regions = canonical_spelling(raw["region"])
    rows, seen = [], set()
    for src, r in raw.iterrows():
        fx = RowFixes("suppliers", src)
        sid = r["supplier_id"].strip().upper()
        if sid != r["supplier_id"]:
            fx.add("supplier_id", "id_format", r["supplier_id"], sid)
        if sid in seen:
            log.reject("suppliers", src, "duplicate supplier_id (first row kept)", r.to_dict()); continue
        rate = r["on_time_rate"].strip()
        if rate.endswith("%"):
            new = round(float(rate[:-1]) / 100, 4); fx.add("on_time_rate", "percent_to_fraction", rate, new); rate = new
        else:
            rate = float(rate) if rate else None
        region = r["region"].strip()
        if not region:
            fx.add("region", "missing_kept_null", "", None); region = None
        elif regions[tidy(region)] != region:
            fx.add("region", "text_case_normalized", region, regions[tidy(region)]); region = regions[tidy(region)]
        seen.add(sid)
        rows.append(dict(supplier_id=sid, name=r["name"].strip(), region=region, on_time_rate=rate, source_row=src))
        fx.commit(log)
    return pd.DataFrame(rows)


def clean_shipments(raw, resolver, log):
    rows, seen = [], {}
    dup = raw.duplicated(keep="first")
    for src, r in raw.iterrows():
        if dup[src]:
            log.reject("shipments", src, "exact duplicate row", r.to_dict()); continue
        fx = RowFixes("shipments", src)
        pid, how = resolver.resolve(r["part_id"])
        if pid is None:
            log.reject("shipments", src, f"part_id {how}", r.to_dict()); continue
        if how != "id":
            fx.add("part_id", {"id_format": "part_id_format", "name": "part_name_to_id",
                               "alias": "part_alias_to_id"}[how], r["part_id"], pid)
        od, prom = date_field(fx, "order_date", r["order_date"]), date_field(fx, "promised_date", r["promised_date"])
        if od is None or prom is None:
            log.reject("shipments", src, "order_date or promised_date unreadable", r.to_dict()); continue
        q_ord, rule = parse_int(r["qty_ordered"])
        if q_ord is None or q_ord <= 0:
            log.reject("shipments", src, "qty_ordered missing or not positive", r.to_dict()); continue
        if rule:
            fx.add("qty_ordered", rule, r["qty_ordered"], q_ord)
        status = STATUS.get(tidy(r["status"]))
        if status is None:
            log.reject("shipments", src, "unknown status", r.to_dict()); continue
        if status != r["status"]:
            fx.add("status_at_extract", "status_normalized", r["status"], status)
        flag, actual = None, None
        if r["actual_date"].strip():
            actual = date_field(fx, "actual_date", r["actual_date"])
            if actual is None:
                flag = "arrival_date_unreadable"; fx.add("actual_date", flag, r["actual_date"], None)
            elif actual < od:
                flag = "arrival_before_order"; fx.add("actual_date", flag, actual, None); actual = None
        elif status != "Open":
            flag = "received_without_date"; fx.add("actual_date", flag, "", None)
        q_rec = q_rej = None
        if status != "Open":
            q_rec, rule = parse_int(r["qty_received"])
            if rule and q_rec is not None:
                fx.add("qty_received", rule, r["qty_received"], q_rec)
            if q_rec is not None and (q_rec < 0 or q_rec > 1.10 * q_ord):
                fx.add("qty_received", "qty_received_implausible", q_rec, None); q_rec = None
            q_rej, rule = parse_int(r["qty_rejected"])
            if q_rej is None and rule == "missing":
                q_rej = 0; fx.add("qty_rejected", "blank_rejected_means_zero", "", 0)
        carrier = r["carrier"].strip() or None
        if carrier is None:
            fx.add("carrier", "missing_kept_null", "", None)
        po = r["po_id"].strip()
        if po in seen:
            log.reject("shipments", src, "conflicting duplicate po_id (first row kept)", r.to_dict()); continue
        seen[po] = src
        rows.append(dict(po_id=po, part_id=pid, order_date=od, promised_date=prom, actual_date=actual,
                         qty_ordered=q_ord, qty_received=q_rec, qty_rejected=q_rej, carrier=carrier,
                         status_at_extract=status, arrival_flag=flag, source_row=src))
        fx.commit(log)
    return pd.DataFrame(rows)


def clean_inventory(raw, resolver, log):
    snaps, counts = [], []
    dup = raw.duplicated(keep="first")
    for src, r in raw.iterrows():
        if dup[src]:
            log.reject("inventory_counts", src, "duplicate scan (exact copy)", r.to_dict()); continue
        fx = RowFixes("inventory_counts", src)
        is_count = r["counted_qty"].strip() != ""
        ts, style = parse_ts(r["timestamp"])
        if ts is None:
            log.reject("inventory_counts", src, "timestamp unreadable", r.to_dict()); continue
        if style != "iso":
            fx.add("timestamp", f"timestamp_format_{style}", r["timestamp"], ts)
        pid, how = resolver.resolve(r["part_id"])
        if pid is None:
            log.reject("inventory_counts", src, f"part_id {how}", r.to_dict()); continue
        if how != "id":
            fx.add("part_id", "part_id_format", r["part_id"], pid)
        loc = LOCATION.get(re.sub(r"[^a-z0-9]", "", tidy(r["location"])))
        if loc is None:
            log.reject("inventory_counts", src, "unknown location", r.to_dict()); continue
        if loc != r["location"]:
            fx.add("location", "location_name_normalized", r["location"], loc)
        sysq, _ = parse_int(r["system_qty"])
        if sysq is None:
            log.reject("inventory_counts", src, "system_qty missing", r.to_dict()); continue
        if is_all_nines(sysq):
            log.reject("inventory_counts", src, "system_qty is a 9999x placeholder", r.to_dict()); continue
        if is_count:
            cnt, _ = parse_int(r["counted_qty"])
            if cnt is None or cnt < 0:
                log.reject("inventory_counts", src, "counted_qty negative or unreadable", r.to_dict()); continue
            counter = r["counter_id"].strip() or None
            if counter is None:
                fx.add("counter_id", "missing_kept_null", "", None)
            counts.append(dict(count_ts=ts, count_date=ts[:10], part_id=pid, location=loc, system_qty=sysq,
                               counted_qty=cnt, counter_id=counter, source_row=src, _fx=fx, _raw=r.to_dict()))
        else:
            snaps.append(dict(snapshot_date=ts[:10], snapshot_ts=ts, part_id=pid, location=loc,
                              system_qty=sysq, source_row=src, _fx=fx, _raw=r.to_dict()))

    snaps = pd.DataFrame(snaps)
    # one snapshot per day, part and location: keep the latest scan of the day
    snaps = snaps.sort_values(["snapshot_date", "part_id", "location", "snapshot_ts", "source_row"])
    later = snaps.duplicated(["snapshot_date", "part_id", "location"], keep="last")
    for _, r in snaps[later].iterrows():
        log.reject("inventory_counts", r["source_row"], "second snapshot same day (latest kept)", r["_raw"])
    snaps = snaps[~later]
    # implausible jump: more than 10x the median for that part and location
    med = snaps.groupby(["part_id", "location"])["system_qty"].transform("median")
    jump = (med > 0) & (snaps["system_qty"] > 10 * med)
    for _, r in snaps[jump].iterrows():
        log.reject("inventory_counts", r["source_row"], "system_qty over 10x its usual level", r["_raw"])
    snaps = snaps[~jump]

    counts = pd.DataFrame(counts)
    same = counts.duplicated(["count_ts", "part_id", "location", "counted_qty"], keep="first")
    for _, r in counts[same].iterrows():
        log.reject("inventory_counts", r["source_row"], "duplicate count", r["_raw"])
    counts = counts[~same]
    for df in (snaps, counts):
        for fx in df["_fx"]:
            fx.commit(log)
    return (snaps.drop(columns=["_fx", "_raw"]).sort_values(["snapshot_date", "part_id", "location"]),
            counts.drop(columns=["_fx", "_raw"]).sort_values(["count_ts", "part_id"]))


def clean_production(raw, resolver, log):
    equip = canonical_spelling([v for v in raw["stop_reason"] if v.strip() and not STOP_MATERIAL.match(v.strip())
                                and tidy(v) not in ("none", "-")])
    rows = []
    for src, r in raw.iterrows():
        fx = RowFixes("production", src)
        d = date_field(fx, "date", r["date"])
        shift = SHIFT.get(tidy(r["shift"]))
        planned, _ = parse_int(r["planned_units"])
        if d is None or shift is None or planned is None or planned < 0:
            log.reject("production", src, "date, shift or planned_units unreadable", r.to_dict()); continue
        if shift != r["shift"]:
            fx.add("shift", "shift_normalized", r["shift"], shift)
        built, _ = parse_int(r["built_units"])
        if built is None:
            fx.add("built_units", "missing_kept_null", r["built_units"], None)
        elif built < 0 or built > planned:
            fx.add("built_units", "built_outside_0_to_planned", built, None); built = None
        down, _ = parse_int(r["downtime_min"])
        if down is None:
            down = 0; fx.add("downtime_min", "blank_downtime_means_zero", r["downtime_min"], 0)
        scrap, _ = parse_int(r["scrap_qty"])
        if scrap is None:
            fx.add("scrap_qty", "missing_kept_null", r["scrap_qty"], None)
        reason = r["stop_reason"].strip()
        cat = part = detail = None
        if tidy(reason) in ("none", "-"):
            fx.add("stop_reason", "placeholder_to_null", reason, None)
        elif reason:
            m = STOP_MATERIAL.match(reason)
            if m:
                cat, detail = "material_shortage", m.group(1).strip()
                part, how = resolver.resolve(detail)
                if part is None:
                    fx.add("stop_part_id", "stop_part_unresolved", detail, None)
                else:
                    fx.add("stop_part_id", f"stop_part_from_{how}", detail, part)
            else:
                cat, detail = "equipment", equip[tidy(reason)]
                if detail != reason:
                    fx.add("stop_detail", "text_case_normalized", reason, detail)
        rows.append(dict(prod_date=d, shift=shift, planned_units=planned, built_units=built, downtime_min=down,
                         scrap_qty=scrap, stop_category=cat, stop_part_id=part, stop_detail=detail,
                         stop_reason_raw=reason or None, source_row=src, _fx=fx, _raw=r.to_dict()))
    df = pd.DataFrame(rows)
    keep = []
    value_cols = ["planned_units", "built_units", "downtime_min", "scrap_qty", "stop_category", "stop_part_id", "stop_detail"]
    for (_, _), grp in df.groupby(["prod_date", "shift"], sort=False):
        if len(grp) == 1:
            keep.append(grp.index[0]); continue
        identical = len(grp[value_cols].astype(str).drop_duplicates()) == 1
        kept = grp.index[0] if identical else grp.index[-1]   # a different later row is a correction
        keep.append(kept)
        for i in grp.index:
            if i != kept:
                reason = "exact duplicate row" if identical else "superseded by later re-entry of same shift"
                log.reject("production", df.loc[i, "source_row"], reason, df.loc[i, "_raw"])
    df = df.loc[sorted(keep)]
    for fx in df["_fx"]:
        fx.commit(log)
    return df.drop(columns=["_fx", "_raw"]).sort_values(["prod_date", "shift"])


def clean_plan_changes(raw, log):
    rows = []
    dup = raw.duplicated(keep="first")
    for src, r in raw.iterrows():
        if dup[src]:
            log.reject("plan_changes", src, "exact duplicate row", r.to_dict()); continue
        fx = RowFixes("plan_changes", src)
        cd, ad = date_field(fx, "change_date", r["change_date"]), date_field(fx, "affected_date", r["affected_date"])
        old, _ = parse_int(r["old_units"])
        new, _ = parse_int(r["new_units"])
        if None in (cd, ad, old, new):
            log.reject("plan_changes", src, "unreadable date or units", r.to_dict()); continue
        reason = r["reason"].strip() or None
        if reason is None:
            fx.add("reason", "missing_kept_null", "", None)
        rows.append(dict(change_date=cd, affected_date=ad, old_units=old, new_units=new, reason=reason, source_row=src))
        fx.commit(log)
    return pd.DataFrame(rows)


def load_emails(raw_dir, suppliers, log):
    text = (raw_dir / "supplier_emails.txt").read_text(encoding="utf-8")
    by_name = {tidy(n): s for s, n in zip(suppliers["supplier_id"], suppliers["name"])}
    rows = []
    for block in re.split(r"^={20,}\s*$", text, flags=re.M):
        block = block.strip("\n")
        if not block.strip():
            continue
        head, _, rest = block.partition("\n\n")
        hdr = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
        body, _, sig = rest.partition("\n-- \n")
        mid = hdr.get("Message-ID", "?")
        fx = RowFixes("emails", mid)
        ts, style = parse_ts(hdr.get("Date", ""), EMAIL_TS_FORMATS)
        if ts is None:
            log.reject("emails", mid, "Date header unreadable", hdr); continue
        if style != "iso":
            fx.add("sent_at", f"timestamp_format_{style}", hdr["Date"], ts)
        sup = by_name.get(tidy(sig.strip().splitlines()[0])) if sig.strip() else None
        if sup is None:
            fx.add("supplier_id", "signature_not_matched", sig.strip()[:60], None)
        rows.append(dict(message_id=mid, sent_at=ts, sent_date=ts[:10], from_address=hdr.get("From", ""),
                         supplier_id=sup, subject=hdr.get("Subject"), body=body.strip()))
        fx.commit(log)
    return pd.DataFrame(rows)


def load_notes(raw_dir, log):
    text = (raw_dir / "shift_notes.txt").read_text(encoding="utf-8")
    header = re.compile(r"^\[(N-\d+)\] (.+?) \| Shift ([AB]) \| (.+)$")
    rows = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().splitlines()
        m = header.match(lines[0]) if lines else None
        if not m:
            log.reject("shift_notes", "?", "header line unreadable", {"block": block}); continue
        fx = RowFixes("shift_notes", m.group(1))
        d = date_field(fx, "note_date", m.group(2))
        if d is None:
            log.reject("shift_notes", m.group(1), "date unreadable", {"block": block}); continue
        rows.append(dict(note_id=m.group(1), note_date=d, shift=m.group(3), supervisor=m.group(4).strip(),
                         text=" ".join(l.strip() for l in lines[1:])))
        fx.commit(log)
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------- run
def run(raw_dir: Path = RAW_DIR, db_path: Path = DB_PATH, alias_file: Path = ALIAS_FILE) -> dict:
    log = Log()
    raw = {n: read_raw(raw_dir, n) for n in
           ("parts", "suppliers", "shipments", "inventory_counts", "production", "plan_changes")}
    resolver = PartResolver(raw["parts"], load_aliases(alias_file))
    clean = {"parts": clean_parts(raw["parts"], log), "suppliers": clean_suppliers(raw["suppliers"], log)}
    clean["shipments"] = clean_shipments(raw["shipments"], resolver, log)
    clean["inventory_snapshots"], clean["cycle_counts"] = clean_inventory(raw["inventory_counts"], resolver, log)
    clean["production"] = clean_production(raw["production"], resolver, log)
    clean["plan_changes"] = clean_plan_changes(raw["plan_changes"], log)
    clean["emails"] = load_emails(raw_dir, clean["suppliers"], log)
    clean["shift_notes"] = load_notes(raw_dir, log)
    clean["cleaning_log"] = pd.DataFrame(log.fixes)
    clean["rejected_rows"] = pd.DataFrame(log.rejects)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA.read_text(encoding="utf-8"))
    for name, df in clean.items():
        df.to_sql(name, con, if_exists="append", index=False)
    con.commit()
    con.close()
    return {"raw": raw, "clean": clean}


def main():
    out = run()
    c = out["clean"]
    print(f"wrote {DB_PATH.relative_to(ROOT)}")
    for name in ("parts", "suppliers", "shipments", "inventory_snapshots", "cycle_counts", "production",
                 "plan_changes", "emails", "shift_notes"):
        print(f"  {name:20s} {len(c[name]):6d} rows")
    print(f"  fixes logged: {len(c['cleaning_log'])}, rows rejected: {len(c['rejected_rows'])}")


if __name__ == "__main__":
    main()
