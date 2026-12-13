"""Charts for the app (display only)."""
from datetime import date

import altair as alt
import pandas as pd

BLUE, ORANGE, GREY, DARK = "#257de0", "#f47230", "#8a8a8a", "#5c5c5c"
PLAIN = "Plain projection (Phase 3 SQL)"
CORRECTED = "Corrected projection (used by the early warning)"
SAFETY = "Safety stock"


def _label(d: str) -> str:
    return date.fromisoformat(d).strftime("%a %d %b")


def projection_chart(proj: pd.DataFrame, safety_stock: float, corrected: pd.DataFrame | None = None,
                     height: int = 300) -> alt.LayerChart:
    """Plain and corrected projected stock per day, with safety stock (one dashed line) and zero.
    Dates are plain calendar days (ordinal labels, so no time zone can shift them), one label per day.
    The corrected projection covers the 7 days the early warning looks at."""
    days = list(proj["day"])
    rows = [dict(date=d, series=PLAIN, stock=float(v)) for d, v in zip(proj["day"], proj["projected_end"])]
    if corrected is not None and len(corrected):
        rows += [dict(date=d, series=CORRECTED, stock=round(float(v), 1))
                 for d, v in zip(corrected["day"], corrected["balance"])]
    rows += [dict(date=d, series=SAFETY, stock=float(safety_stock)) for d in (days[0], days[-1])]
    data = pd.DataFrame(rows)
    data["day"] = data["date"].map(_label)
    order = [_label(d) for d in days]
    domain = [PLAIN, CORRECTED, SAFETY]
    x = alt.X("day:O", sort=order, title=None, axis=alt.Axis(labelAngle=-45, labelOverlap=False))
    enc = dict(
        x=x, y=alt.Y("stock:Q", title="units"),
        color=alt.Color("series:N", scale=alt.Scale(domain=domain, range=[BLUE, ORANGE, DARK]),
                        legend=alt.Legend(title=None, orient="top", labelLimit=0)),
        strokeDash=alt.StrokeDash("series:N", scale=alt.Scale(domain=domain, range=[[1, 0], [1, 0], [6, 4]]),
                                  legend=None),
        tooltip=[alt.Tooltip("date:N", title="date"), "series:N", alt.Tooltip("stock:Q", title="units")])
    lines = alt.Chart(data[data["series"] != SAFETY]).mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=60)
                                                                 ).encode(**enc)
    safety = alt.Chart(data[data["series"] == SAFETY]).mark_line(strokeWidth=2).encode(**enc)
    zero = alt.Chart(pd.DataFrame({"y": [0.0]})).mark_rule(color=GREY).encode(y="y:Q")
    return (lines + safety + zero).properties(height=height, width="container")
