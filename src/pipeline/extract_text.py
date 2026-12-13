"""Phase 4 (rules): pull part, new date and cause out of supplier emails and shift notes.

    python -m src.pipeline.extract_text          # reads data/clean/plant.sqlite, adds 2 tables

Inputs: the emails and shift_notes tables (built from data/raw/ by clean.py), plus parts,
shipments and the hand-written reference/part_aliases.csv. Nothing else.
Outputs (new tables in the same database):
  email_signals  one row per email: kind, po_id, part_id, new_date, cause, how each was found
  note_signals   one row per signal in a note (a note can hold several): kind, part_id, qty, date

Everything is a plain rule (regular expressions). The steps for an email:
  1. drop quoted reply lines (starting with ">"): they repeat OLD information
  2. kind:  other (invoice/price/holiday) > delay > pull_in > confirm, by keywords
  3. PO:    "PO-12345" in subject or body; its part comes from the shipments table
  4. part:  if no PO, the longest part name or alias found in the text
  5. date:  the first date AFTER a trigger phrase ("arrive on", "pushed to", "New ETA",
            "Revised delivery", "early, on", "on schedule for"); dates without a year get the
            year that puts them closest to one week after the email was sent
  6. cause: the words after "due to", "we have", "because of", or inside "(...)" after "slips"
"""
import re
import sqlite3
from datetime import date, timedelta

import pandas as pd

from .clean import DB_PATH
from .parts_lookup import load_aliases, tidy

MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun",
                                          "jul", "aug", "sep", "oct", "nov", "dec"])}
MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
# (pattern, which groups hold day / month / year). Checked in this order; later patterns
# may not reuse text an earlier one already matched.
DATE_PATTERNS = [
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), ("y", "m", "d")),                  # 2026-03-04
    (re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b"), ("m", "d", "y")),                  # 03/04/2026 (US)
    (re.compile(r"\b(\d{2})\.(\d{2})\.(\d{4})\b"), ("d", "m", "y")),                # 04.03.2026 (Europe)
    (re.compile(r"\b(\d{2})\.(\d{2})\.(?!\d)"), ("d", "m")),                        # 04.03.  (no year)
    (re.compile(rf"\b(\d{{1,2}}) {MON} (\d{{4}})\b", re.I), ("d", "M", "y")),       # 4 March 2026
    (re.compile(rf"\b{MON} (\d{{1,2}}), (\d{{4}})\b", re.I), ("M", "d", "y")),      # Mar 4, 2026
    (re.compile(rf"\b{MON} (\d{{1,2}})\b(?!,? \d{{4}})", re.I), ("M", "d")),        # March 4 / Tue Mar 4
    (re.compile(rf"\b(\d{{1,2}})-{MON}\b(?!-\d)", re.I), ("d", "M")),               # 4-Mar
]
DATE_TRIGGERS = re.compile(r"arrive on|pushed to|new eta|revised delivery|early, on|on schedule for", re.I)
KIND_RULES = [
    ("other", re.compile(r"invoice|price (increase|adjustment)|holiday|plant will be closed", re.I)),
    ("delay", re.compile(r"delay|slips|pushed to|will now arrive|revised|cannot ship|regret", re.I)),
    ("pull_in", re.compile(r"\bearly\b", re.I)),
    ("confirm", re.compile(r"confirm|on schedule", re.I)),
]
CAUSE_PATTERNS = [re.compile(p, re.I) for p in (
    r"due to ([^,.]+)", r"we have ([^,.]+)", r"because of ([^,.]+)", r"slips about \d+ days \(([^)]+)\)")]
CAUSE_GROUPS = {  # cause text -> category
    "port congestion": "logistics", "customs": "logistics", "carrier": "logistics",
    "raw material": "material", "quality hold": "quality", "machine breakdown": "capacity",
}
PO = re.compile(r"\bPO-\d{5}\b")


# ------------------------------------------------------------------------- dates
def infer_year(month: int, day: int, sent: date) -> date | None:
    """A date written without a year: take the year that lands closest to one week after sending."""
    target = sent + timedelta(days=7)
    options = []
    for y in (sent.year - 1, sent.year, sent.year + 1):
        try:
            options.append(date(y, month, day))
        except ValueError:
            pass
    return min(options, key=lambda d: abs((d - target).days)) if options else None


def find_dates(text: str, sent: date) -> list[tuple[int, str]]:
    """All dates in the text as (position, 'YYYY-MM-DD'), in reading order."""
    found, taken = [], []
    for rx, roles in DATE_PATTERNS:
        for m in rx.finditer(text):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            parts = dict(zip(roles, m.groups()))
            month = int(parts["m"]) if "m" in parts else MONTHS[parts["M"][:3].lower()]
            day = int(parts["d"])
            try:
                d = date(int(parts["y"]), month, day) if "y" in parts else infer_year(month, day, sent)
            except ValueError:
                d = None
            if d:
                found.append((m.start(), d.isoformat()))
                taken.append((m.start(), m.end()))
    return sorted(found)


# ------------------------------------------------------------------------- parts
class PartFinder:
    """Finds part names/aliases in free text. Longest name wins ('pack lid' before 'lid')."""
    def __init__(self, con, alias_file=None):
        names = pd.read_sql("SELECT part_id, name FROM parts", con)
        aliases = load_aliases(alias_file) if alias_file else load_aliases()
        pairs = [(tidy(n), p) for p, n in zip(names["part_id"], names["name"])]
        pairs += [(t, p) for t, p in zip(aliases["tidy"], aliases["part_id"])]
        pairs = sorted(set(pairs), key=lambda x: -len(x[0]))
        self.patterns = [(re.compile(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])"), p, t) for t, p in pairs]

    def find(self, text: str):
        """Return (part_id, matched name) of the earliest, then longest, name in the text."""
        low = tidy(text)
        best = None
        for rx, pid, t in self.patterns:
            m = rx.search(low)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), pid, t)
        return (best[1], best[2]) if best else (None, None)


# ------------------------------------------------------------------------- emails
def unquoted(body: str) -> str:
    return "\n".join(l for l in body.splitlines() if not l.lstrip().startswith(">"))


def extract_email(row, finder: PartFinder, po_part: dict) -> dict:
    sent = date.fromisoformat(row["sent_date"])
    text = unquoted(row["body"])
    full = f"{row['subject']}\n{text}"
    kind = next((k for k, rx in KIND_RULES if rx.search(full)), "other")
    out = dict(message_id=row["message_id"], sent_date=row["sent_date"], supplier_id=row["supplier_id"],
               kind=kind, po_id=None, part_id=None, part_found_by=None, new_date=None, date_found_by=None,
               cause_text=None, cause_category=None, part_supplier_mismatch=0)
    if kind == "other":
        return out
    pos = PO.findall(full)
    if pos:
        out["po_id"] = pos[0]
        if pos[0] in po_part:
            out["part_id"], out["part_found_by"] = po_part[pos[0]], "po_number"
    if out["part_id"] is None:
        pid, name = finder.find(full)
        if pid:
            out["part_id"], out["part_found_by"] = pid, f"name:{name}"
    dates = find_dates(text, sent)
    trig = DATE_TRIGGERS.search(text)
    after = [d for p, d in dates if trig and p >= trig.end()]
    if after:
        out["new_date"], out["date_found_by"] = after[0], f"after '{trig.group(0).lower()}'"
    elif dates:
        out["new_date"], out["date_found_by"] = dates[0][1], "first date in text"
    for rx in CAUSE_PATTERNS:
        m = rx.search(text)
        if m:
            c = m.group(1).strip().removeprefix("a ").removeprefix("an ")
            out["cause_text"] = c
            out["cause_category"] = next((v for k, v in CAUSE_GROUPS.items() if k in c.lower()), "other")
            break
    return out


# ------------------------------------------------------------------------- notes
NOTE_RULES = [  # (kind, regex, what the groups mean)
    ("shortage", re.compile(r"waiting on (.+?)\.", re.I), ("part",)),
    ("shortage", re.compile(r"Ran out of (.+?), lost (\d+) min", re.I), ("part", "qty")),
    ("shortage", re.compile(r"\bNo (.+?) at line side", re.I), ("part",)),
    ("missing_stock", re.compile(r"could not find a pallet of (.+?) in the warehouse", re.I), ("part",)),
    ("part_scrap", re.compile(r"Scrapping a lot of (.+?) at the station \(~(\d+)\)", re.I), ("part", "qty")),
    ("pack_scrap", re.compile(r"(\d+) packs failed EOL test", re.I), ("qty",)),
    ("looks_low", re.compile(r"(?:^|\. )([^.]+?) bin looked low", re.I), ("part",)),
    ("plan_heads_up", re.compile(rf"plan goes up to ~(\d+)/day from ({MON} \d{{1,2}})", re.I), ("qty", "date", None)),
    ("equipment", re.compile(r"([A-Za-z ]+?), lost about (\d+) min", re.I), ("detail", "qty")),
]
DOWNTIME = re.compile(r"~?(\d+) min")


def extract_note(row, finder: PartFinder) -> list[dict]:
    text, out = row["text"], []
    for kind, rx, roles in NOTE_RULES:
        for m in rx.finditer(text):
            g = dict(zip([r for r in roles if r], m.groups()))
            sig = dict(note_id=row["note_id"], note_date=row["note_date"], shift=row["shift"], kind=kind,
                       part_id=None, part_text=g.get("part"), qty=int(g["qty"]) if g.get("qty") else None,
                       date=None, detail=g.get("detail"))
            if "part" in g:
                sig["part_id"], _ = finder.find(g["part"])
            if kind == "shortage" and sig["qty"] is None:
                dm = DOWNTIME.search(m.group(0))
                sig["qty"] = int(dm.group(1)) if dm else None
            if "date" in g:
                found = find_dates(g["date"], date.fromisoformat(row["note_date"]))
                sig["date"] = found[0][1] if found else None
            out.append(sig)
    if not out:
        out.append(dict(note_id=row["note_id"], note_date=row["note_date"], shift=row["shift"], kind="normal",
                        part_id=None, part_text=None, qty=None, date=None, detail=None))
    return out


# ------------------------------------------------------------------------- run
def run(con: sqlite3.Connection, alias_file=None) -> dict:
    finder = PartFinder(con, alias_file)
    po_part = dict(con.execute("SELECT po_id, part_id FROM shipments").fetchall())
    part_supplier = dict(con.execute("SELECT part_id, supplier_id FROM parts").fetchall())
    emails = pd.read_sql("SELECT * FROM emails ORDER BY message_id", con)
    notes = pd.read_sql("SELECT * FROM shift_notes ORDER BY note_id", con)
    es = pd.DataFrame([extract_email(r, finder, po_part) for _, r in emails.iterrows()])
    es["part_supplier_mismatch"] = [int(p is not None and s is not None and part_supplier.get(p) != s)
                                    for p, s in zip(es["part_id"], es["supplier_id"])]
    ns = pd.DataFrame([s for _, r in notes.iterrows() for s in extract_note(r, finder)])
    es.to_sql("email_signals", con, if_exists="replace", index=False)
    ns.to_sql("note_signals", con, if_exists="replace", index=False)
    con.commit()
    return {"email_signals": es, "note_signals": ns}


def main():
    con = sqlite3.connect(DB_PATH)
    out = run(con)
    es, ns = out["email_signals"], out["note_signals"]
    print("email kinds:", es["kind"].value_counts().to_dict())
    d = es[es["kind"] == "delay"]
    print(f"delay emails: {len(d)}, with part: {d.part_id.notna().sum()}, with new date: {d.new_date.notna().sum()}, "
          f"with cause: {d.cause_text.notna().sum()}")
    print("note signals:", ns["kind"].value_counts().to_dict())


if __name__ == "__main__":
    main()
