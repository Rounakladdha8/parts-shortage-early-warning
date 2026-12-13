# Parts Shortage Early Warning: instructions for Claude

Follow `docs/project_rules.md` exactly. In short:
- One phase at a time; after each: test, explain plainly, ask 3 check questions, wait for OK.
- Never tune data or rules to improve a result; report small results honestly.
- Pipeline (`src/pipeline`) and app (`app/`) read only `data/raw/` and the hand-written `reference/part_aliases.csv`.
  Never `answers/`, never `src.generate`, never `eval_runs`. `tests/test_guards.py` enforces this.
- Build/tune on seeds 42-46. Seeds 1001-1020 stay ungenerated until the single final Phase 5 test.
- Phase 5 replays day by day with only what was known by day d (see rule 4).
- `.env` holds the optional API key and is never committed.
