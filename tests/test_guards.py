"""Standing guards for every phase. These protect the honesty of the results."""
from pathlib import Path

import pandas as pd
import pytest

from src.generate import config as C
from tests.guard import find_violations

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- the real project
def test_project_pipeline_and_app_follow_the_rules():
    assert find_violations(ROOT) == []


def test_heldout_seeds_only_with_their_single_result():
    """Before the final test, 1001-1020 had to be absent. The final test has now run once (2026-12-12),
    so held-out data may exist only together with its recorded result, which is never regenerated."""
    if (ROOT / "data" / "eval_runs").exists() or (ROOT / "answers" / "eval_runs").exists():
        assert (ROOT / "results" / "final_test_by_seed.csv").exists()
    assert set(C.DEV_SEEDS).isdisjoint(C.EVAL_SEEDS)
    assert C.DEV_SEEDS == [42, 43, 44, 45, 46]


def test_warning_settings_are_frozen():
    """Rule 5c: the official and secondary settings may not change after the held-out test is defined."""
    import json
    frozen = dict(overdue_grace_days=2, email_buffer_days=0, use_count_gaps=True, count_gap_days=1,
                  use_usage_ratio=True, usage_lookback_days=3, usage_ratio_min=1.15, usage_ratio_max=2.0,
                  use_note_alerts=True, note_alert_days=5)
    official = json.loads((ROOT / "src" / "evaluate" / "chosen_setting.json").read_text())
    secondary = json.loads((ROOT / "src" / "evaluate" / "secondary_setting.json").read_text())
    assert official == {**frozen, "use_emails": False}
    assert secondary == {**frozen, "use_emails": True}


def test_generator_never_writes_the_alias_file():
    """The alias file must be written by hand, not produced from the generator's own alias list."""
    for f in (ROOT / "src" / "generate").glob("*.py"):
        assert "part_aliases" not in f.read_text(encoding="utf-8"), f


@pytest.fixture(scope="module")
def dev_raw_dirs(tmp_path_factory):
    """Raw folders for all build/tune seeds 42-46. Dev runs are regenerated in a temp folder if absent."""
    from src.generate.generate import generate
    dirs = [ROOT / "data" / "raw"]
    for s in C.DEV_SEEDS[1:]:
        d = ROOT / "data" / "dev_runs" / f"seed_{s}" / "raw"
        if not d.exists():
            base = tmp_path_factory.mktemp(f"seed_{s}")
            generate(s, base / "raw", base / "answers")
            d = base / "raw"
        dirs.append(d)
    return dirs


def test_alias_file_only_contains_names_seen_in_raw_data(dev_raw_dirs):
    """Every alias in reference/part_aliases.csv must be a string that really appears in the raw
    data of a build/tune seed (42-46). (Skipped until the file is written in Phase 2.)"""
    path = ROOT / "reference" / "part_aliases.csv"
    if not path.exists():
        pytest.skip("alias file is written by hand in Phase 2")
    from src.pipeline.parts_lookup import load_aliases, tidy
    raw = tidy(" ".join(f.read_text(encoding="utf-8") for d in dev_raw_dirs for f in d.iterdir()))
    aliases = load_aliases(path)                 # also checks columns and alias clashes
    missing = [a for a in aliases["alias"] if tidy(a) not in raw]
    assert not missing, f"aliases not found in raw data of seeds 42-46: {missing}"


def test_alias_file_points_to_real_parts():
    path = ROOT / "reference" / "part_aliases.csv"
    if not path.exists():
        pytest.skip("alias file is written by hand in Phase 2")
    from src.pipeline.parts_lookup import PartResolver, load_aliases
    parts = pd.read_csv(ROOT / "data" / "raw" / "parts.csv", dtype=str, keep_default_na=False)
    PartResolver(parts, load_aliases(path))      # raises if an alias uses an unknown part id


def test_every_listed_name_is_resolvable():
    """Every name the listing tool found must now resolve (except unknown part IDs, which are rejected)."""
    listed = ROOT / "reference" / "unmatched_part_names.csv"
    path = ROOT / "reference" / "part_aliases.csv"
    if not (path.exists() and listed.exists()):
        pytest.skip("needs the alias file and the listing")
    from src.pipeline.parts_lookup import PartResolver, load_aliases
    parts = pd.read_csv(ROOT / "data" / "raw" / "parts.csv", dtype=str, keep_default_na=False)
    res = PartResolver(parts, load_aliases(path))
    names = pd.read_csv(listed, dtype=str)
    names = names[names["kind"] == "name"]
    unresolved = [n for n in names["tidied"] if res.resolve(n)[0] is None]
    assert not unresolved, unresolved


@pytest.mark.parametrize("seed_index", [1, 2, 3, 4], ids=["seed_43", "seed_44", "seed_45", "seed_46"])
def test_every_name_in_dev_seeds_is_resolvable(dev_raw_dirs, seed_index):
    """Every part name found in dev seeds 43-46 must resolve through parts.csv or the alias file
    (unknown part IDs such as P099 are rejected by the cleaner, so they are not counted)."""
    path = ROOT / "reference" / "part_aliases.csv"
    if not path.exists():
        pytest.skip("alias file is written by hand in Phase 2")
    from src.pipeline.list_part_names import list_names
    names, _ = list_names([dev_raw_dirs[seed_index]], new_only=True)
    missing = sorted(names.loc[names["kind"] == "name", "tidied"]) if len(names) else []
    assert not missing, f"{len(missing)} names not in reference/part_aliases.csv: {missing}"


# ---------------------------------------------------------------- prove the guard can fail
BAD_CODE = {
    "import src.generate": "import src.generate\n",
    "import src.generate.config as C": "import src.generate.config as C\n",
    "from src.generate import config": "from src.generate import config\n",
    "from src.generate.config import PART": "from src.generate.config import PART\n",
    "from src import generate": "from src import generate\n",
    "relative: from ..generate import config": "from ..generate import config\n",
    "relative: from .. import generate": "from .. import generate\n",
    "importlib string": "import importlib\nimportlib.import_module('src.generate.config')\n",
    "path with slash": "open('answers/scenarios.json')\n",
    "pathlib join": "from pathlib import Path\nPath('x') / 'answers' / 'scenarios.json'\n",
    "windows path": "open(r'..\\\\answers\\\\true_shipments.csv')\n",
    "held-out runs": "p = 'data/eval_runs/seed_1001/raw'\n",
}


@pytest.mark.parametrize("label", list(BAD_CODE))
@pytest.mark.parametrize("folder", ["src/pipeline", "app"])
def test_guard_catches_bad_code(tmp_path, folder, label):
    f = tmp_path / folder / "bad.py"
    f.parent.mkdir(parents=True)
    f.write_text(BAD_CODE[label], encoding="utf-8")
    assert find_violations(tmp_path), f"guard missed: {label} in {folder}"


def test_guard_catches_sql_reading_answers(tmp_path):
    f = tmp_path / "src/pipeline/load.sql"
    f.parent.mkdir(parents=True)
    f.write_text("SELECT * FROM read_csv('answers/true_shipments.csv');", encoding="utf-8")
    assert find_violations(tmp_path)


def test_guard_allows_clean_code(tmp_path):
    f = tmp_path / "src/pipeline/clean.py"
    f.parent.mkdir(parents=True)
    f.write_text("import pandas as pd\nRAW = 'data/raw'\naliases = pd.read_csv('reference/part_aliases.csv')\n"
                 "# the app's question box gives answers only from query results\n", encoding="utf-8")
    assert find_violations(tmp_path) == []
