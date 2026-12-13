# Project rules

These rules protect the honesty of the results. They are fixed **before** any detector is built.
Changing one later must be written down here with the date and the reason.

## 1. Way of working
- One phase at a time. After each phase: run the tests, explain it in plain English, ask 3 questions
  to check understanding, and wait for an OK before the next phase.
- Never change the data or the rules just to improve a result. Report the result even if it is small.

## 2. What the pipeline and app may read
- **Allowed:** `data/raw/` and the hand-written `reference/part_aliases.csv`.
- **Never:** `answers/` (the answer key), the generator code `src/generate` (it knows the true names,
  aliases and scenarios), or the held-out runs.
- Part-name matching comes only from the raw data plus `reference/part_aliases.csv`. That file is
  written by hand, and every alias in it must be a string that actually appears in `data/raw/`.
- Only `src/generate` (which writes it) and `src/evaluate` (which scores, after the pipeline has run)
  may open `answers/`.
- Enforced by `tests/test_guards.py`.

## 3. Seeds
- **Build and tune on seeds 42-46 only.** Seed 42 is `data/raw/`; 43-46 come from
  `python -m src.generate.generate --dev`.
- **Seeds 1001-1020 stay untouched** (not generated, not looked at) until the single final Phase 5 test.
  After that test, nothing is tuned again.

## 4. Phase 5 replays day by day: no hindsight
The backtest walks through the 180 days. On day *d* (the decision is made at the end of day *d*), a
method may use **only what was known by the end of day *d***:

| Source | Known on day *d* only if |
|---|---|
| shipments | `order_date` ≤ *d*. The arrival date, `qty_received` and `qty_rejected` count only if `actual_date` ≤ *d*; otherwise the PO is **open** on day *d*. The raw `status` column reflects the extract day (2026-07-03) and must **not** be used; status is worked out again for each day. |
| inventory_counts | `timestamp` ≤ end of day *d* (snapshots and counts). A count's correction is known only once it shows up in a later snapshot. |
| production | `date` ≤ *d* |
| plan_changes | `change_date` ≤ *d* (a change entered later is unknown, even if it affects an earlier day) |
| supplier emails | `Date` header ≤ *d* |
| shift notes | note date ≤ *d* |
| parts, suppliers | master data, treated as known all along (the scorecard `on_time_rate` is the plant's file value) |

- Anything learned from history (supplier lateness, normal scrap level, usage rates, thresholds) is
  computed from data up to day *d* only.
- **Orders with no usable arrival date** (`actual_date` is NULL and `arrival_flag` is set: arrived
  "before" it was ordered, or "Received" with no date) count as **incoming** (not yet arrived) on
  day *d* while *d* ≤ `promised_date` + 14 days. After that they are dropped from the projection and
  put on a **buyer check** list ("confirm whether this order arrived"). The same rule applies to all
  three methods.
- **No alerts before 7 days of history.** The projection learns working weekdays and the normal
  plan from production history; with less than 7 calendar days of history it would plan zero use
  on weekdays not seen yet. So no method (basic rule, projection baseline, early warning) raises an
  alert on an as-of date earlier than the first production date + 6 days (seed 42: 2026-01-11), and
  those days are left out of the scoring for all three alike.
- Row-level cleaning (formats, duplicates, typos) may use the whole file. A production re-entry
  correction is assumed to have been entered on the same day as the shift.

## 5. Phase 5 compares three methods, with the same response to an alert
1. **Basic rule:** alert when system stock (warehouse + line side, latest snapshot) is below safety stock.
2. **Projection baseline (stronger):** project stock for days *d*+1 to *d*+7 from the latest system stock,
   plus open orders arriving on their **original promised dates**, minus the **current plan** (with the
   plan changes known by day *d*) × `qty_per_unit`. Alert when projected stock falls below zero within 7 days.
3. **Early warning:** the projection, plus evidence from emails (revised dates), overdue POs, count
   gaps, notes and scrap.

- **Same response for all three:** an alert triggers the same action (one expedite rule, fixed before
  any results are seen), replayed in the simulator.
- **Reported for each method** on the 20 held-out runs: line-stop days, days of warning before each
  shortage, missed shortages and false alarms.
- If the early warning does not beat the projection baseline, that is the result, and it is reported.
