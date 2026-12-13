# Parts Shortage Early Warning

> **All data in this project is simulated.** It describes an invented battery pack assembly line.
> The suppliers, people, emails and email domains are fictional. No real company, supplier or plant
> data is used. This project is **not affiliated with, endorsed by or based on data from Tesla** or
> any other company.

**Question:** Which part will stop the line in the next 7 days, why, and how early can we know?

**Dashboard (Tableau Public):**
[Parts Shortage Early Warning (simulated data)](https://public.tableau.com/app/profile/rounak.laddha/viz/Book2_17971294905140/PartsShortageEarlyWarningsimulateddata)

## The problem

An assembly line stops when a single part runs out. The usual signal, "stock is below safety stock",
is easy to compute but fires all the time and says nothing about *when* the part will actually run
out. A production control analyst would rather know, about a week ahead, which part will stop the line
and why: a late supplier, a stock count that does not match the system, heavy scrap, or a plan increase.

This project builds that early warning on a simulated plant and tests it honestly against two simpler
rules, on simulated runs that were not used to build it.

## How it works

1. **Simulated plant (180 days).** Python simulates a battery pack line: 20 parts from 8 fictional
   suppliers, purchase orders, deliveries, stock counts, a daily build plan, plan changes, and supplier
   emails and shift notes as free text. Each run plants shortage causes: late suppliers, wrong stock
   counts, high scrap and plan increases. The data is then made messy on purpose (typos, nicknames for
   parts, mixed date formats, duplicates, missing values). What really happened is saved separately in
   `answers/`, which the pipeline and app never read.
2. **Cleaning into SQLite.** Every fix and every rejected row is logged (`cleaning_log`, `rejected_rows`).
   Part nicknames are matched with a hand-written alias file, `reference/part_aliases.csv`.
3. **SQL risk projection.** Plain SQL with CTEs and window functions projects each part's stock day by
   day for 14 days from stock, open orders and the build plan, and gives days of supply and a risk level.
4. **Reading emails and notes.** Simple rules (regular expressions, no AI model) pull the part, the new
   date and the cause out of supplier emails and shift notes.
5. **Early warning.** The projection is corrected with evidence: an overdue order with no news stops
   counting after 2 days, a fresh stock count that disagrees with the system changes today's stock,
   stock falling faster than the plan explains scales up future use, and a "missing pallet" shift note
   raises an alert. Supplier emails can also move an order's date; that is the *secondary* version (see
   below). A part is flagged when its corrected stock goes below zero within 7 days.
6. **Fair test.** Every day is replayed using only what was known by that day. Every method gets the same
   response to an alert (rush 5 days of use, arriving 3 days later), and the line is re-simulated to
   count line-stop days.
7. **App and dashboard.** A Streamlit app shows parts at risk, "why is this flagged?" with the evidence
   and source records, a question box that answers only from database queries, and the results. A CSV
   export feeds the Tableau dashboard.

The honesty rules (no hindsight, held-out runs, same response for every method, no tuning to improve
a result) are written down in [docs/project_rules.md](docs/project_rules.md) and enforced by tests.

## Results (held-out test)

Settings were tuned only on runs 42-46 and then frozen. Runs 1001-1020 were generated afterwards and
tested **once**; nothing was changed after seeing the results. The official method is the early warning
**without** supplier emails: it was chosen on the tuning runs by a rule written down beforehand. The
version that also reads emails is reported as **secondary**.

20 runs, 312 real shortages in total ([results/final_test_summary.csv](results/final_test_summary.csv)):

| Method | Line-stop days (total) | Per run: mean ± sd (range) | Shortages caught / missed | Median days of warning | False alarms (total) | Rush orders |
|---|---|---|---|---|---|---|
| No response (reference) | 823 | 41.2 ± 6.6 (31-54) | 0 / 312 | - | 0 | 0 |
| 1. Basic rule: stock below safety stock | 369 | 18.4 ± 6.5 (10-36) | 290 / 22 | 4 | 1,247 | 1,550 |
| 2. Projection: stock below zero within 7 days | 604 | 30.2 ± 4.9 (22-42) | 210 / 102 | 7 | 331 | 542 |
| **3. Early warning, official (no emails)** | **473** | 23.6 ± 8.2 (12-41) | 246 / 66 | 7 | **393** | 680 |
| 3b. Early warning, secondary (all evidence) | 430 | 21.5 ± 6.7 (11-41) | 278 / 34 | 7 | 390 | 675 |

What this says:

- **Official early warning vs projection:** about 22% fewer line-stop days (473 vs 604), better on 17 of
  20 runs, and 36 more shortages caught, still with about a week of warning. The cost is about 19% more
  false alarms (393 vs 331, roughly 3 more per run) and about 25% more rush orders.
- **The basic rule had the fewest line-stop days (369), but not because it is better.** It alarms on
  almost everything: 1,247 false alarms (nearly 4 times the projection's) and 1,550 rush orders, with
  only 4 days of warning. The test assumes every rush order arrives in 3 days, which flatters a rule
  that rushes everything. A real plant could not act on about 62 false alarms per run.
- **Secondary (all evidence):** a little better again (430 line-stop days, 34 missed) with about the same
  false alarms. It is labelled secondary because it was not the frozen choice, and the simulated emails
  are cleaner than real ones.
- **Results vary a lot between runs** (about ±5-8 line-stop days per run), so single runs prove little.
  Differences under about 10 stop days in total should be read as noise.

## Limits

- **This is a stress test, not a typical plant.** Shortage causes are planted on purpose, so the line
  stops far more often than a healthy plant's would: across the five tuning runs (42-46) it stops on
  34-41 of 155 working days and loses 20-23% of planned packs. Results describe how the methods behave
  under heavy shortage pressure, not expected savings at a real site.
- **Open-loop replay.** Alerts come from the original data and their rush orders are then simulated. In
  reality a rush order would also change later data and later alerts. The same simplification applies
  to every method.
- Large plan increases (+25-40%) happen 5 times per run: 2 planted and 3 as normal business. In the
  tuning runs, 12 of the 15 normal ones stopped the line too, often by tipping a part already squeezed
  by another cause. Both causes are credited.
- **Emails and shift notes come from templates.** They use a fixed set of sentence patterns. Real
  messages are far more varied, so text extraction here works better than it would on real email.
- **The plain projection assumes an overdue order arrives tomorrow.** This is optimistic: a late
  supplier can keep a part looking safe until it runs out (run 42, 2026-02-19: LV Sense Harness rated
  LOW with 1.2 days of stock, two days before a line stop). The projection also ignores orders the plant
  has not placed yet, so short-lead parts can be flagged and then refilled in time (false alarms).
- The plant's ordering rule is a simple reorder-point rule that ignores plan changes; real planning
  systems differ.
- True causes are found by "what if" re-runs. A small "butterfly effect" (removing one cause reshuffles
  later luck) can still blur attribution.

## How to run it

Python 3.11. From the project folder:

```
pip install -r requirements.txt
python -m src.generate.generate                 # simulate run 42 -> data/raw/ and answers/ (already included)
python -m src.pipeline.clean                    # clean data/raw/ into data/clean/plant.sqlite
python -m src.pipeline.extract_text             # read supplier emails and shift notes
python -m src.pipeline.risk --asof 2026-03-27   # risk table as of one day
python -m src.pipeline.export_tableau           # exports/risk_by_day.csv and projection_by_day.csv
streamlit run app/streamlit_app.py              # the app (builds the database if it is missing)
python -m pytest tests -q                       # all tests
```

To repeat the evaluation: `python -m src.generate.generate --dev` (tuning runs 43-46), then
`python -m src.evaluate.backtest`; `python -m src.generate.generate --eval` makes the held-out runs.
`src/evaluate/final_test.py` refuses to run a second time once its results exist.

`.env.example` is a template for an optional API key for a possible AI step. Nothing in this repository
uses it, and `.env` is never committed.

## Project layout

- `data/raw/`: the messy simulated plant data (the only data input to the pipeline)
- `answers/`: what really happened in run 42 (the pipeline and app never read it)
- `reference/part_aliases.csv`: hand-written part nicknames
- `src/generate/`: the simulator
- `src/pipeline/`: cleaning, SQL, text rules, early warning, Tableau export
- `src/evaluate/`: backtest, tuning and the held-out test
- `app/`: the Streamlit app
- `results/`: held-out test results (run once)
- `docs/data_dictionary.md`: every column, plus the known data quality issues
- `docs/project_rules.md`: the honesty rules
- `tests/`: tests, including guards that stop the pipeline and app from reading the answer key

## How it was built

I built this project with AI coding tools (Claude Code). I set the question, the rules and the design
decisions, worked one phase at a time, reviewed each phase's tests and results before moving on, and
wrote the part alias file by hand. `CLAUDE.md` holds the instructions the AI tool worked under.
