# Parts Shortage Early Warning

> **All data in this project is simulated.** It describes an invented battery-pack assembly line. The suppliers, people, emails, and email domains are fictional. No real company, supplier, or plant data is used. This project is **not affiliated with, endorsed by, or based on data from Tesla** or any other company.

**Business question:** Which part is likely to stop the production line within the next seven days, why is it at risk, and how early can production control respond?

## Executive Control Tower

[![Battery Pack Production Control Dashboard](./Executive%20Control%20Tower.png)](https://public.tableau.com/app/profile/rounak.laddha/viz/Book2_17971294905140/PartsShortageEarlyWarningsimulateddata)

- [Open the interactive Tableau Public dashboard](https://public.tableau.com/app/profile/rounak.laddha/viz/Book2_17971294905140/PartsShortageEarlyWarningsimulateddata)
- [Open the Tableau Cloud workbook — sign-in required](https://us-east-1.online.tableau.com/#/site/rladdha-koy6ydwt/views/BatteryPackProductionControl-EarlyWarning/ExecutiveControlTower?:iid=1)

### Dashboard snapshot

On the selected simulated production date, the control tower shows:

- **20** active BOM parts monitored
- **8** parts at risk within seven days
- **1.1 days** of minimum inventory runway
- **22% fewer simulated line-stop days** than the projection baseline
- Supplier exposure and delivery-recovery information for every flagged component
- Historical warning patterns across the 180-day simulation

## The problem

An assembly line can stop when a single required part runs out. The usual signal—“stock is below safety stock”—is easy to calculate, but it can fire repeatedly and does not explain when the part will actually run out.

A production-control analyst needs to know, approximately one week ahead:

- Which part could stop the line?
- How much inventory runway remains?
- What caused the risk?
- Which supplier is responsible?
- When is the next delivery expected?
- Will that delivery arrive before the projected shortage?

This project builds that early-warning system on a simulated battery-pack assembly plant and tests it against two simpler inventory rules using held-out simulation runs that were not used to develop the method.

## How it works

1. **Simulated plant — 180 days**

   Python simulates a battery-pack assembly line containing 20 parts from eight fictional suppliers. The simulation generates purchase orders, deliveries, stock counts, a daily build plan, plan changes, supplier emails, and shift notes.

   Each run plants several potential shortage causes:

   - Late suppliers
   - Incorrect stock counts
   - High burn or scrap
   - Missing pallets
   - Production-plan increases

   The source data is intentionally made messy with typos, part nicknames, mixed date formats, duplicate rows, and missing values.

   What actually happened is saved separately in `answers/`. The pipeline and application never read that answer key.

2. **Cleaning into SQLite**

   The pipeline cleans and validates the raw files before loading them into SQLite.

   Every repair and rejected row is recorded in:

   - `cleaning_log`
   - `rejected_rows`

   Part nicknames are matched using the manually maintained file `reference/part_aliases.csv`.

3. **SQL inventory-risk projection**

   SQL queries using CTEs and window functions project the inventory position of every part for the next 14 days.

   The projection combines:

   - Current inventory
   - Average daily consumption
   - Open purchase orders
   - Expected delivery dates
   - Daily production requirements
   - Production-plan changes

   It produces days of supply, projected shortage dates, and severity levels.

4. **Reading supplier emails and shift notes**

   Deterministic regular-expression rules extract the affected part, revised delivery date, and root cause from simulated supplier emails and shift notes.

   No AI model is required for this step.

5. **Evidence-adjusted early warning**

   The projection is corrected using operational evidence:

   - An overdue purchase order with no updated supplier information stops being treated as immediately available.
   - A recent physical stock count can replace the system inventory value.
   - Inventory falling faster than planned consumption increases projected future usage.
   - A missing-pallet shift note raises an alert.
   - Supplier emails can revise an order’s expected arrival date in the secondary model.

   A component is flagged when its corrected inventory is projected to fall below zero within seven days.

6. **Fair backtest**

   Every simulated day is replayed using only information available by that date.

   Every method receives the same operational response to an alert:

   - Expedite five days of inventory usage
   - Expedited material arrives three days later

   The production line is then re-simulated to measure line-stop days.

7. **Application and dashboard**

   A Streamlit application provides:

   - Parts currently at risk
   - Root-cause evidence
   - Supporting source records
   - Delivery-recovery details
   - Database-grounded questions and answers
   - Backtest results

   CSV exports feed the Tableau Executive Control Tower.

The evaluation rules—no hindsight, held-out runs, identical responses for every method, and no tuning after seeing final results—are documented in [docs/project_rules.md](docs/project_rules.md) and enforced by automated tests.

## Results: held-out test

Settings were tuned only on runs 42–46 and then frozen. Runs 1001–1020 were generated afterward and tested once. Nothing was changed after examining the held-out results.

The official method is the early warning model **without supplier emails**. It was selected on the tuning runs using a rule documented before the final evaluation.

The version that also reads supplier emails is reported separately as the **secondary model**.

The held-out evaluation contains 20 runs and 312 real simulated shortages. Detailed results are available in [results/final_test_summary.csv](results/final_test_summary.csv).

| Method | Line-stop days | Per-run mean ± SD (range) | Shortages caught / missed | Median warning | False alarms | Rush orders |
|---|---:|---:|---:|---:|---:|---:|
| No response | 823 | 41.2 ± 6.6 (31–54) | 0 / 312 | — | 0 | 0 |
| Basic rule: stock below safety stock | 369 | 18.4 ± 6.5 (10–36) | 290 / 22 | 4 days | 1,247 | 1,550 |
| Projection: below zero within seven days | 604 | 30.2 ± 4.9 (22–42) | 210 / 102 | 7 days | 331 | 542 |
| **Early warning: official, without emails** | **473** | **23.6 ± 8.2 (12–41)** | **246 / 66** | **7 days** | **393** | **680** |
| Early warning: secondary, all evidence | 430 | 21.5 ± 6.7 (11–41) | 278 / 34 | 7 days | 390 | 675 |

## What the results mean

### Official early warning vs. projection

Compared with the standard seven-day inventory projection, the official early-warning method produced:

- **22% fewer simulated line-stop days:** 473 instead of 604
- Better results in **17 of 20** held-out runs
- **36 additional shortages caught:** 246 instead of 210
- Approximately one week of median warning
- About **19% more false alarms:** 393 instead of 331
- About **25% more rush orders:** 680 instead of 542

The method therefore improves simulated production continuity, but the operational trade-off is additional expedites and false alarms.

### Why the basic rule is not necessarily better

The basic safety-stock rule produced the fewest line-stop days, but it alerted on almost everything:

- 1,247 false alarms
- 1,550 rush orders
- Only four days of median warning

The evaluation assumes every expedited order arrives after three days. This assumption favors an aggressive method that expedites nearly every component.

A real production-control team would struggle to act on approximately 62 false alarms per simulation run.

### Secondary model

The secondary model produced:

- 430 line-stop days
- 278 shortages caught
- 34 shortages missed
- 390 false alarms

It is labeled secondary because it was not the frozen official choice, and the simulated supplier emails are cleaner than real operational messages.

### Variability

Results vary substantially between runs—approximately ±5 to ±8 line-stop days per run. A single simulation run therefore provides weak evidence.

Differences below approximately 10 total stop days should be interpreted cautiously.

## Technology

- **Python:** simulation, data generation, validation, evaluation, and exports
- **SQL and SQLite:** CTEs, window functions, projections, root-cause queries, and reporting
- **Pandas:** cleaning, transformations, validation, and aggregation
- **Tableau:** executive production-control dashboard
- **Streamlit:** operational investigation application
- **Pytest:** pipeline, evaluation, and information-leakage safeguards
- **Regular expressions:** deterministic extraction from simulated emails and shift notes

## Project limitations

- **This is a stress test, not a typical healthy plant.** Shortage causes are planted intentionally, so line stops occur much more frequently than they would in a stable production environment.

- Across the five tuning runs, the line stops during 34–41 of 155 working days and loses approximately 20–23% of planned packs. These results describe behavior under severe shortage pressure, not expected savings at a real facility.

- **The replay is open-loop.** Alerts are generated from the original simulation data, after which expedited orders are simulated. In reality, an expedite would change later operational data and future alerts.

- Large production-plan increases of 25–40% occur five times per run: two planted events and three routine business changes. In the tuning runs, 12 of the 15 routine increases also contributed to line stops.

- **Emails and shift notes are template-generated.** Real operational messages would contain significantly more language variation, ambiguity, and missing information.

- **The plain projection assumes an overdue order arrives tomorrow.** This optimistic assumption can make a component appear safe until shortly before the production line stops.

- The projection also ignores orders that have not yet been placed. Short-lead components can therefore generate false alarms and still be replenished before the projected shortage.

- The simulated plant uses a simplified reorder-point policy that does not fully account for production-plan changes.

- Root causes are estimated using counterfactual re-simulations. Removing one cause can change later random events, creating a limited butterfly effect in attribution.

## How to run the project

Requires Python 3.11.

From the project directory:

```bash
pip install -r requirements.txt

# Generate the primary simulated run
python -m src.generate.generate

# Clean the raw files and load SQLite
python -m src.pipeline.clean

# Extract evidence from supplier emails and shift notes
python -m src.pipeline.extract_text

# Generate the risk table for one selected date
python -m src.pipeline.risk --asof 2026-03-27

# Export Tableau input files
python -m src.pipeline.export_tableau

# Run the operational application
streamlit run app/streamlit_app.py

# Execute automated tests
python -m pytest tests -q
```

To repeat the evaluation:

```bash
# Generate development and tuning runs
python -m src.generate.generate --dev

# Run the backtest
python -m src.evaluate.backtest

# Generate held-out evaluation runs
python -m src.generate.generate --eval
```

`src/evaluate/final_test.py` refuses to execute a second time after its result files exist, protecting the held-out evaluation from repeated tuning.

`.env.example` is a template for an optional API key for possible future AI functionality. Nothing in the current repository uses it, and `.env` is excluded from version control.

## Project structure

```text
parts-shortage-early-warning/
├── answers/                       # Ground truth; never read by the pipeline or app
├── app/                           # Streamlit operational application
├── data/
│   ├── raw/                       # Intentionally messy simulated inputs
│   └── clean/                     # Cleaned SQLite database
├── docs/
│   ├── data_dictionary.md         # Column definitions and quality issues
│   └── project_rules.md           # Evaluation and honesty rules
├── exports/                       # Tableau input files
├── reference/
│   └── part_aliases.csv           # Hand-maintained component aliases
├── results/                       # Held-out evaluation results
├── src/
│   ├── evaluate/                  # Backtests and held-out evaluation
│   ├── generate/                  # Plant simulator
│   └── pipeline/                  # Cleaning, SQL, evidence, and exports
├── tests/                         # Automated tests and leakage guards
├── Executive Control Tower.png    # Dashboard preview
├── requirements.txt
└── README.md
```

## Data and evaluation integrity

The project includes explicit safeguards against information leakage:

- The production pipeline never imports from `answers/`.
- The Streamlit application never reads the answer key.
- Risk predictions use only information available as of the selected date.
- The same response policy is applied to every alerting method.
- Held-out runs are generated separately from tuning runs.
- The official model selection rule was documented before final evaluation.
- Automated tests enforce these constraints.

## Author

**Rounak Laddha**

- [GitHub](https://github.com/Rounakladdha8)
- [Tableau Public](https://public.tableau.com/app/profile/rounak.laddha)
