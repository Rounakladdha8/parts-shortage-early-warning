# Parts Shortage Early Warning

> **All data in this project is SIMULATED.** It describes an invented battery pack assembly line.
> No real company, supplier, person or plant data is used. Suppliers and email domains are fictional.

**Question:** Which part will stop the line in the next 7 days, why, and how early can we know?

*Status: Phase 1 (data generation) done. The rest of this README (problem, method, results) will be
written in Phase 7.*

## Run it
```
pip install -r requirements.txt
python -m src.generate.generate          # seed 42 -> data/raw/ and answers/
python -m src.generate.generate --dev    # dev seeds 43-46
python -m pytest tests -q
streamlit run app/streamlit_app.py      # the app (builds data/clean/plant.sqlite if missing)
```

## Project layout
- `data/raw/`: the messy plant data (the only input to the pipeline)
- `answers/`: the answer key: what really happened (the pipeline and app never read it)
- `app/`: the Streamlit app (parts at risk, why is this flagged?, question box, results)
- `docs/data_dictionary.md`: what every column means, plus the known data quality issues
- `docs/project_rules.md`: the honesty rules (no hindsight, held-out seeds, same response to alerts)

## Limits
- **This is a stress test, not a typical plant.** Shortage causes are planted on purpose, so the line
  stops far more often than a healthy plant's would: across the five dev seeds (42-46) it stops on
  34-41 of 155 working days and loses 20-23% of planned packs (seed 42: 36 days, 20%). Results describe
  how the methods behave under heavy shortage pressure, not expected savings at a real site.
- Large plan increases (+25-40%) happen 5 times per run: 2 planted and 3 as normal business. In the
  dev seeds, 12 of the 15 normal ones stopped the line too, often by tipping a part already squeezed
  by another cause. Both causes are credited.
- **Emails and shift notes come from templates.** They use a fixed set of sentence patterns with varied
  part names, date formats and reply quotes. Real messages are far more varied, so text-extraction
  accuracy here will be **higher than it would be on real email**.
- **The stock projection assumes an overdue order arrives tomorrow.** An open order already past its
  promised date has no better date in the order data, so the plain projection treats it as
  arriving the next day. This is optimistic: a late supplier can keep a part looking safe until it
  runs out (seed 42, 2026-02-19: LV Sense Harness rated LOW with 1.2 days of stock, two days
  before a line stop). The projection also ignores orders the plant has not placed yet, so
  short-lead parts can be flagged and then refilled in time (false alarms).
- The plant's ordering rule is a simple reorder-point rule that ignores plan changes; real planning
  systems differ.
- True causes are found by "what if" re-runs plus a physical-reach check. A small "butterfly effect"
  (removing one cause reshuffles later luck) can still blur attribution.
