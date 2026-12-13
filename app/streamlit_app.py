"""Parts Shortage Early Warning - Streamlit app (Phase 6).

    streamlit run app/streamlit_app.py

Pages: Parts at risk | Why is this flagged? | Ask a question | Results (held-out test)
The official early warning ("no emails") is the default; "all evidence" is a labelled secondary view.
All data is simulated.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import altair as alt  # noqa: E402
import streamlit as st  # noqa: E402

from app.charts import projection_chart  # noqa: E402
from app.logic import (QUESTION_HELP, SIMULATED_NOTE, VERSIONS, Plant, answer,  # noqa: E402
                       ensure_db, load_results)

METHOD_COLORS = ["#8a8a8a", "#257de0", "#f47230", "#00b894", "#6a4ce2"]  # fixed order, never cycled

st.set_page_config(page_title="Parts Shortage Early Warning (simulated)", layout="wide")


@st.cache_resource(show_spinner="Building the database from data/raw ...")
def get_plant() -> Plant:
    return Plant(ensure_db())


plant = get_plant()

# ------------------------------------------------------------------ sidebar
st.sidebar.title("Parts Shortage Early Warning")
st.sidebar.warning("SIMULATED DATA. A made-up battery pack line with fictional suppliers.")
page = st.sidebar.radio("Page", ["Parts at risk", "Why is this flagged?", "Ask a question", "Results"])
EXAMPLE_DAY = "2026-03-27"
EXAMPLE_LABEL = "example day: stock count mismatch"
asof = st.sidebar.select_slider(
    "As of (end of day)", options=plant.days,
    value=EXAMPLE_DAY if EXAMPLE_DAY in plant.days else plant.days[-1],
    help="Every view uses only what was known by the end of this day. Starts on an example day.")
version = st.sidebar.radio(
    "Early-warning version", list(VERSIONS), format_func=lambda v: VERSIONS[v]["label"], index=0,
    help="Official = the setting frozen before the held-out test. Secondary = also reads supplier emails.")
if version == "secondary":
    st.sidebar.info("You are looking at the SECONDARY view (all evidence, incl. supplier emails). "
                    "The official result is 'no emails'.")

st.caption(SIMULATED_NOTE)


def version_banner():
    if version == "official":
        st.success(f"**{VERSIONS['official']['label']}** (default)")
    else:
        st.warning(f"**{VERSIONS['secondary']['label']}**. This is NOT the official version.")


# ------------------------------------------------------------------ page 1
if page == "Parts at risk":
    st.header(f"Parts at risk, as of end of {asof}" + (f" ({EXAMPLE_LABEL})" if asof == EXAMPLE_DAY else ""))
    version_banner()
    df = plant.at_risk(asof, version)
    flagged = df[df["early_warning"]]
    c = st.columns(4)
    c[0].metric("Flagged by early warning", len(flagged))
    c[1].metric("Projection rule (below zero in 7 days)", int(df["projection_rule"].sum()))
    c[2].metric("Basic rule (below safety stock now)", int(df["basic_rule"].sum()))
    c[3].metric("Parts", len(df))
    st.markdown("Early warning = projected stock (corrected with evidence) goes below zero within 7 days, "
                "or a pallet is reported missing and not counted since. The other two rules are shown for comparison.")
    show = st.toggle("Show all parts", value=len(flagged) == 0)
    view = df if show else flagged
    cols = ["part_id", "part_name", "supplier", "early_warning", "first_short_date", "days_to_short",
            "lowest_stock_7d", "stock_now", "safety_stock", "avg_daily_use", "days_of_supply",
            "next_delivery_date", "next_delivery_qty", "projection_rule", "basic_rule", "reasons"]
    if len(view):
        st.dataframe(view[cols], hide_index=True, use_container_width=True,
                     column_config={"early_warning": st.column_config.CheckboxColumn("early warning"),
                                    "reasons": st.column_config.NumberColumn("evidence items"),
                                    "next_delivery_qty": st.column_config.NumberColumn(format="%d")})
        st.caption("next_delivery_date / next_delivery_qty: earliest expected arrival among orders open at the "
                   "as-of day (an overdue order is shown as expected tomorrow, as in the plain projection), "
                   "and the total quantity expected that day. Display only: not part of any warning rule.")
    else:
        st.info("No part is flagged by the early warning on this day. Turn on 'Show all parts' to see every part.")
    st.subheader("Export for Tableau")
    st.download_button("Download this day's table (CSV)", df.drop(columns=[]).to_csv(index=False),
                       file_name=f"parts_at_risk_{version}_{asof}.csv", mime="text/csv")
    proj = plant.base(asof)["projection"]
    st.download_button("Download this day's 14-day projection (CSV)", proj.to_csv(index=False),
                       file_name=f"projection_{asof}.csv", mime="text/csv")
    st.caption("Every as-of day at once: run `python -m src.pipeline.export_tableau` "
               "(writes exports/risk_by_day.csv and exports/projection_by_day.csv).")

# ------------------------------------------------------------------ page 2
elif page == "Why is this flagged?":
    st.header("Why is this flagged?")
    version_banner()
    df = plant.at_risk(asof, version)
    labels = {r.part_id: f"{r.part_id} {r.part_name}" + ("  [FLAGGED]" if r.early_warning else "")
              for r in df.itertuples()}
    pid = st.selectbox("Part (flagged parts first)", list(labels), format_func=labels.get)
    w = plant.why(asof, pid, version)
    r = w["row"]
    if w["alert"]:
        st.error(f"**{labels[pid].replace('  [FLAGGED]', '')}** is FLAGGED as of {asof}.")
    else:
        st.success(f"**{labels[pid]}** is not flagged by the early warning as of {asof}.")
    c = st.columns(5)
    c[0].metric("Stock in system", int(r["stock_now"]))
    c[1].metric("Safety stock", int(r["safety_stock"]))
    c[2].metric("Days of supply", r["days_of_supply"])
    c[3].metric("Lowest stock in 7 days (corrected)", int(r["lowest_stock_7d"]))
    c[4].metric("First short date", r["first_short_date"] if isinstance(r["first_short_date"], str) else "none")

    st.subheader("Evidence the early warning used")
    if w["evidence"]:
        for e in w["evidence"]:
            st.markdown(f"- {e}")
    else:
        st.markdown("_No corrections apply: the plain projection is used as is._")
    if not w["emails_used"]:
        st.caption("The official version does not read supplier emails. Any emails are listed below as context only.")

    st.subheader("Projected stock: plain vs corrected (what the early warning used)")
    st.altair_chart(projection_chart(w["projection"], r["safety_stock"], w["corrected"]),
                    use_container_width=True)
    p = w["projection"].rename(columns={"day": "date", "projected_end": "projected stock"})
    st.caption("Stock at the end of each day. Blue: plain projection from the Phase 3 SQL (14 days). "
               "Orange: the same projection after the evidence corrections listed above, over the 7 days the "
               "early warning looks at. The part is flagged if orange goes below zero (grey line). "
               "Dashed: safety stock.")
    with st.expander("Projection tables"):
        st.markdown("Plain projection")
        st.dataframe(p, hide_index=True, use_container_width=True)
        st.markdown("Corrected projection (used by the early warning)")
        st.dataframe(w["corrected"].rename(columns={"day": "date", "balance": "corrected stock"}).round(1),
                     hide_index=True, use_container_width=True)

    st.subheader("Source records (last 21 days)")
    t1, t2, t3, t4 = st.tabs([f"Open orders ({len(w['orders'])})", f"Cycle counts ({len(w['counts'])})",
                              f"Supplier emails ({len(w['emails'])})", f"Shift notes ({len(w['notes'])})"])
    t1.dataframe(w["orders"], hide_index=True, use_container_width=True)
    t2.dataframe(w["counts"], hide_index=True, use_container_width=True)
    with t3:
        for e in w["emails"].itertuples():
            with st.expander(f"{e.message_id} {e.sent_date}: {e.subject}"):
                st.text(e.body)
                st.caption(f"Read as: {e.kind}, PO {e.po_id}, new date {e.new_date}, cause {e.cause_text}")
    t4.dataframe(w["notes"], hide_index=True, use_container_width=True)

# ------------------------------------------------------------------ page 3
elif page == "Ask a question":
    st.header("Ask a question")
    version_banner()
    st.markdown("Answers come **only from query results** on the plant data as of the selected day. "
                "There is no AI model here: the question is matched to one of a fixed set of queries, and the "
                "answer is built from the rows it returns. Anything else is declined.")
    st.caption("Try: " + " · ".join(QUESTION_HELP))
    q = st.text_input("Question", placeholder="Why is the enclosure lid flagged?")
    if q:
        a = answer(plant, q, asof, version)
        (st.info if a["ok"] else st.warning)(a["text"])
        if a["ok"]:
            st.caption(f"Query used: {a['source']}")
            st.dataframe(a["table"], hide_index=True, use_container_width=True)

# ------------------------------------------------------------------ page 4
else:
    st.header("Results: held-out test on 20 unseen simulated runs")
    res = load_results()
    if res is None:
        st.warning("No results file yet (results/final_test_summary.csv).")
        st.stop()
    summary, by_seed = res
    st.markdown(
        "Seeds 1001-1020 were generated only after every setting was frozen, and the test was run **once**. "
        "Each method got the **same response** to an alert: rush 5 days of use, arriving 3 days later. "
        "The official method is the early warning **without emails**; *all evidence* is a secondary result.")
    tbl = summary.rename(columns={
        "method": "Method", "line_stop_days_total": "Line-stop days", "per_seed_mean": "Stop days per run (mean)",
        "per_seed_sd": "± sd", "per_seed_min": "best run", "per_seed_max": "worst run", "caught": "Caught",
        "missed": "Missed", "median_warn_days": "Median days of warning", "false_alarms_total": "False alarms",
        "false_alarms_per_seed_mean": "False alarms per run", "expedites": "Rush orders",
        "seeds_better_than_projection": "Runs better than projection",
        "seeds_worse_than_projection": "Runs worse than projection"})
    st.dataframe(tbl.drop(columns=["events", "false_alarms_per_seed_sd", "vs_projection_stop_days_mean"]),
                 hide_index=True, use_container_width=True)
    st.caption(f"{int(summary['events'].iloc[0])} real shortages across the 20 runs.")

    order = list(summary["method"])
    color = alt.Color("method:N", sort=order, scale=alt.Scale(domain=order, range=METHOD_COLORS),
                      legend=alt.Legend(title=None, orient="bottom", columns=1, labelLimit=0))
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Line-stop days (lower is better)")
        st.altair_chart(alt.Chart(summary).mark_bar(cornerRadiusEnd=4, size=18).encode(
            y=alt.Y("method:N", sort=order, title=None, axis=alt.Axis(labelLimit=320)),
            x=alt.X("line_stop_days_total:Q", title="total over 20 runs"), color=alt.Color(
                "method:N", scale=alt.Scale(domain=order, range=METHOD_COLORS), legend=None),
            tooltip=["method", "line_stop_days_total", "per_seed_mean", "per_seed_sd"]
        ).properties(height=220), use_container_width=True)
    with c2:
        st.subheader("False alarms (lower is better)")
        st.altair_chart(alt.Chart(summary).mark_bar(cornerRadiusEnd=4, size=18).encode(
            y=alt.Y("method:N", sort=order, title=None, axis=alt.Axis(labelLimit=320)),
            x=alt.X("false_alarms_total:Q", title="total over 20 runs"), color=alt.Color(
                "method:N", scale=alt.Scale(domain=order, range=METHOD_COLORS), legend=None),
            tooltip=["method", "false_alarms_total", "false_alarms_per_seed_mean", "expedites"]
        ).properties(height=220), use_container_width=True)

    st.subheader("How much it varies by run")
    st.altair_chart(alt.Chart(by_seed).mark_circle(size=80, opacity=0.85).encode(
        x=alt.X("seed:O", title="held-out run (seed)"), y=alt.Y("line_stop_days:Q", title="line-stop days"),
        color=color, tooltip=["method", "seed", "line_stop_days", "false_alarms", "caught", "missed"]
    ).properties(height=320), use_container_width=True)
    st.caption("Each dot is one method on one run. The spread between runs (about ±5-8 days) is as large as "
               "some differences between methods, so single runs prove little.")
    with st.expander("Per-run table"):
        st.dataframe(by_seed.drop(columns=["warn_days_list"]), hide_index=True, use_container_width=True)

    st.subheader("How to read this")
    st.markdown(
        "- **Official early warning vs projection:** 473 vs 604 line-stop days (about 22% fewer), "
        "better on 17 of 20 runs, for about 19% more false alarms (393 vs 331).\n"
        "- **Basic rule:** fewest stop days (369), but it alarms on almost everything: 1,247 false alarms and "
        "1,550 rush orders, with only 4 days of warning. Our test assumes every rush order arrives in 3 days; "
        "a real plant could not act on that many.\n"
        "- **Secondary (all evidence):** 430 stop days with the same false alarms. Labelled secondary because "
        "it was not the frozen choice, and the simulated emails are cleaner than real ones.\n"
        "- **Limits:** open-loop replay (alerts from the original data, rush orders then simulated); a deliberate "
        "stress test with heavy line stops; emails and notes come from templates.")
