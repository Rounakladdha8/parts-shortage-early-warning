"""Guard rules that keep the pipeline and app honest.

The pipeline (src/pipeline) and the app (app/) may only learn from:
  * data/raw/                      - the messy plant data
  * reference/part_aliases.csv     - a HAND-WRITTEN alias file, every alias seen in the raw data
They must never:
  * import the generator (src.generate), which knows the true part names, aliases and scenarios
  * read the answer key (answers/)
  * touch the held-out evaluation seeds (data/eval_runs/, answers/eval_runs/)
"""
import ast
import re
from pathlib import Path

GUARDED_DIRS = ("src/pipeline", "app")
TEXT_SUFFIXES = {".py", ".sql", ".toml", ".yaml", ".yml", ".json", ".cfg", ".ini", ".txt", ".md"}
PATH_PATTERN = re.compile(r"""answers\s*[/\\]|["']answers["']|eval_runs""")
GENERATE_PATTERN = re.compile(r"src[./\\]generate")


def _bad_imports(tree: ast.AST) -> list[str]:
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bad += [a.name for a in node.names if a.name == "src.generate" or a.name.startswith("src.generate.")]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            names = [a.name for a in node.names]
            if mod == "src.generate" or mod.startswith("src.generate."):
                bad.append(f"from {mod}")
            elif mod == "src" and "generate" in names:
                bad.append("from src import generate")
            elif node.level > 0 and (mod == "generate" or mod.startswith("generate.") or "generate" in names):
                bad.append(f"relative import of generate (level {node.level})")
    return bad


def find_violations(root: Path) -> list[str]:
    """Return a list of human-readable rule breaks found under root's guarded folders."""
    out = []
    for d in GUARDED_DIRS:
        folder = root / d
        if not folder.exists():
            continue
        for f in folder.rglob("*"):
            if not f.is_file() or f.suffix not in TEXT_SUFFIXES:
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            rel = f.relative_to(root).as_posix()
            if f.suffix == ".py":
                try:
                    out += [f"{rel}: imports generator ({b})" for b in _bad_imports(ast.parse(text))]
                except SyntaxError:
                    out.append(f"{rel}: could not parse")
            if GENERATE_PATTERN.search(text):
                out.append(f"{rel}: refers to src.generate")
            if PATH_PATTERN.search(text):
                out.append(f"{rel}: refers to answers/ or eval_runs")
    return out
