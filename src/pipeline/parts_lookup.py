"""Turn any way of writing a part into its part ID.

Knowledge comes ONLY from:
  * data/raw/parts.csv               (part IDs and their names)
  * reference/part_aliases.csv       (hand-written: part_id, alias; tab- or comma-separated)

Matching is done on a tidied form: trimmed, lower case, single spaces.
Order of checks:
  1. a part ID typed in any format: P004, P-004, p004, " P004 "   -> "id" / "id_format"
  2. a name from parts.csv                                         -> "name"
  3. an alias from the hand-written file                           -> "alias"
  otherwise unresolved (None).
"""
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
ALIAS_FILE = ROOT / "reference" / "part_aliases.csv"
ID_FORMAT = re.compile(r"^p-?(\d{3})$")


def tidy(s) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def load_aliases(path: Path = ALIAS_FILE) -> pd.DataFrame:
    """Read the alias file (tab or comma) and check it is well-formed."""
    df = pd.read_csv(path, sep=None, engine="python", dtype=str, keep_default_na=False)
    df.columns = [c.strip().lower() for c in df.columns]
    if list(df.columns) != ["part_id", "alias"]:
        raise ValueError(f"{path.name}: columns must be part_id, alias (found {list(df.columns)})")
    df["part_id"] = df["part_id"].str.strip().str.upper()
    df["tidy"] = df["alias"].map(tidy)
    clash = df.groupby("tidy")["part_id"].nunique()
    if (clash > 1).any():
        raise ValueError(f"{path.name}: alias points to two parts: {list(clash[clash > 1].index)}")
    return df


class PartResolver:
    def __init__(self, parts_raw: pd.DataFrame, aliases: pd.DataFrame):
        self.ids = {tidy(p).upper() for p in parts_raw["part_id"]}
        self.names = {tidy(n): tidy(p).upper() for p, n in zip(parts_raw["part_id"], parts_raw["name"])}
        unknown = set(aliases["part_id"]) - self.ids
        if unknown:
            raise ValueError(f"alias file uses part ids not in parts.csv: {sorted(unknown)}")
        self.aliases = dict(zip(aliases["tidy"], aliases["part_id"]))

    def resolve(self, raw) -> tuple[str | None, str]:
        """Return (part_id or None, how it was matched)."""
        if raw is None:
            return None, "missing"
        t = tidy(raw)
        if not t:
            return None, "missing"
        m = ID_FORMAT.match(t)
        if m:
            pid = f"P{m.group(1)}"
            if pid not in self.ids:
                return None, "unknown_id"
            return pid, ("id" if raw == pid else "id_format")
        if t in self.names:
            return self.names[t], "name"
        if t in self.aliases:
            return self.aliases[t], "alias"
        return None, "unresolved"
