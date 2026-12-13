"""List every part name in the raw data that does not match a part ID or a parts.csv name.

This is the starting point for the HAND-WRITTEN alias file reference/part_aliases.csv.
It reads only data/raw/.

    python -m src.pipeline.list_part_names                       # seed 42 (data/raw)
    python -m src.pipeline.list_part_names --dev --new-only      # dev seeds 43-46, only names the
                                                                 # alias file does not cover yet

Where part names appear:
  structured: shipments.part_id, inventory_counts.part_id,
              production.stop_reason ("Material shortage - X", "MATL SHORT X", "Waiting on parts: X")
  free text:  shift notes and supplier emails, in phrases found by reading the files
              ("waiting on X.", "No X at line side", "Delay notice - X", ...)

A reference is already resolvable, so it is NOT listed, when after tidying (trim, lower case,
single spaces) it is:
  * a part ID in any typed format: P004, P-004, p004, " P004 "
  * a name that appears in parts.csv
Output: printed table + reference/unmatched_part_names.csv (a helper, regenerated each run).
"""
import argparse
import re
from collections import defaultdict
from pathlib import Path

import pandas as pd

from .parts_lookup import ALIAS_FILE, load_aliases

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
DEV_RAW = [ROOT / "data" / "dev_runs" / f"seed_{s}" / "raw" for s in (43, 44, 45, 46)]
ID_FORMAT = re.compile(r"^p-?(\d{3})$")

STOP_REASON = re.compile(r"^(?:material shortage\s*-\s*|matl short\s+|waiting on parts:\s*)(.+)$", re.I)
NOTE_PATTERNS = [
    re.compile(r"waiting on (.+?)\.", re.I),
    re.compile(r"Ran out of (.+?),", re.I),
    re.compile(r"No (.+?) at line side", re.I),
    re.compile(r"Scrapping a lot of (.+?) at the station", re.I),
    re.compile(r"(?:^|\. )([^.]+?) bin looked low", re.I),
    re.compile(r"pallet of (.+?) in the warehouse", re.I),
]
EMAIL_PATTERNS = [
    re.compile(r"^Subject: (?:Order confirmation|Good news|Delay notice) - (.+)$", re.I | re.M),
    re.compile(r"\bour (.+?) (?:shipment|order)\b", re.I),
    re.compile(r"\bThe (.+?) for ", re.I),
    re.compile(r"\(\d+ pcs (.+?)\)", re.I),
]


def tidy(s: str) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def list_names(raw_dirs: list[Path], new_only: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    parts = pd.concat([pd.read_csv(d / "parts.csv", dtype=str, keep_default_na=False) for d in raw_dirs])
    known_ids = {tidy(p) for p in parts["part_id"]}
    known_names = {tidy(n) for n in parts["name"]}
    if new_only:                                     # also hide names the alias file already covers
        known_names |= set(load_aliases(ALIAS_FILE)["tidy"])
    found = defaultdict(lambda: {"spellings": set(), "sources": set(), "seeds": set(), "count": 0})
    for raw in raw_dirs:
        _scan(raw, known_ids, known_names, found)
    rows = [dict(tidied=t, kind=k, occurrences=r["count"], seeds="|".join(sorted(r["seeds"])),
                 sources="|".join(sorted(r["sources"])), spellings=" / ".join(sorted(r["spellings"])))
            for (t, k), r in found.items()]
    return pd.DataFrame(rows).sort_values(["kind", "tidied"]).reset_index(drop=True), parts


def _scan(RAW, known_ids, known_names, found):
    seed = RAW.parent.name if RAW.parent.name.startswith("seed_") else "seed_42"

    def consider(raw: str, source: str):
        t = tidy(raw)
        if not t:
            return
        m = ID_FORMAT.match(t)
        if m and f"p{m.group(1)}" in known_ids:
            return                                   # a known ID, just typed differently
        if t in known_names:
            return                                   # matches parts.csv already
        kind = "unknown_part_id" if m else "name"
        rec = found[(t, kind)]
        rec["spellings"].add(raw.strip())
        rec["sources"].add(source)
        rec["seeds"].add(seed)
        rec["count"] += 1

    for f in ("shipments", "inventory_counts"):
        for v in pd.read_csv(RAW / f"{f}.csv", dtype=str, keep_default_na=False)["part_id"]:
            consider(v, f"{f}.part_id")
    for v in pd.read_csv(RAW / "production.csv", dtype=str, keep_default_na=False)["stop_reason"]:
        m = STOP_REASON.match(v.strip())
        if m:
            consider(m.group(1), "production.stop_reason")
    notes = (RAW / "shift_notes.txt").read_text(encoding="utf-8")
    for line in notes.splitlines():
        if line.startswith("[N-"):
            continue
        for rx in NOTE_PATTERNS:
            for m in rx.finditer(line):
                consider(m.group(1), "shift_notes")
    emails = (RAW / "supplier_emails.txt").read_text(encoding="utf-8")
    for rx in EMAIL_PATTERNS:
        for m in rx.finditer(emails):
            consider(m.group(1), "supplier_emails")



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", action="store_true", help="scan dev seeds 43-46 instead of seed 42")
    ap.add_argument("--new-only", action="store_true", help="hide names already in the alias file")
    args = ap.parse_args()
    df, parts = list_names(DEV_RAW if args.dev else [RAW], new_only=args.new_only)
    out = "unmatched_part_names_seeds_43_46.csv" if args.dev else "unmatched_part_names.csv"
    (ROOT / "reference").mkdir(exist_ok=True)
    df.to_csv(ROOT / "reference" / out, index=False)
    pd.set_option("display.width", 200, "display.max_colwidth", 60, "display.max_rows", 200)
    print(df.to_string())
    print("\nparts.csv names (what each alias should map to):")
    print(parts[["part_id", "name"]].drop_duplicates("part_id").to_string(index=False))


if __name__ == "__main__":
    main()
