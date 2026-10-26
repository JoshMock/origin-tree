#!/usr/bin/env python3
"""Deterministic guardrails for this repo.

These are the checks a reviewer would otherwise have to remember: the invariants
that make the provenance model hold. They are mechanical on purpose. An agent
(including a weak one) cannot argue with them, and neither can I at 11pm.

Two things to keep straight when adding a check here:

* **Check behaviour, not source shape, wherever it is cheap.** The table check
  imports the schema and compares real objects; only checks that are *about* source
  text (a hardcoded URL, a print in a library) read source text, which is what a
  linter does and nothing more.
* **A check must name the fix.** Every failure prints the file and line and says
  what the correct code does instead, because the reader is usually an agent that
  has never seen this repo's conventions.

Usage::

    uv run python scripts/checks.py            # fast: invariants only (pre-commit)
    uv run python scripts/checks.py --full     # adds ruff and pytest (pre-push)
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "genealogy"
TESTS = ROOT / "tests"

#: Modules that legitimately need no test file of their own.
NO_TEST_ALLOWED = {"__init__", "__main__", "cli"}

LICENCE_STATUSES = {"open", "restricted", "needs-check"}

#: Only these modules may write to stdout. Library code returns values; it does not
#: print, so that a caller (the CLI, a report renderer, a test) decides the format.
PRINT_ALLOWED = {"cli.py"}


class Failure(Exception):
    """A guardrail tripped. The message is shown to the agent verbatim."""


def _source_files() -> list[Path]:
    return sorted(p for p in SRC.glob("*.py") if p.name != "__init__.py")


def check_tables_registered() -> None:
    """Every model is in TABLES, and every TABLES entry is a model.

    A model that exists but is not registered silently has no table, and the insert
    path iterates TABLES — so the rows vanish with no error. That is the failure this
    catches, and it happened once already.
    """
    from pydantic import BaseModel

    from genealogy import models

    declared = {
        name
        for name, obj in vars(models).items()
        if isinstance(obj, type) and issubclass(obj, BaseModel) and obj is not BaseModel
    }
    table_names = [name for name, _ in models.TABLES]

    unregistered = sorted(declared - {model.__name__ for _, model in models.TABLES})
    if unregistered:
        raise Failure(
            f"{', '.join(unregistered)}: model class declared in models.py but missing from TABLES "
            "— it would have no table and its rows would be dropped. Add it to TABLES."
        )
    if len(set(table_names)) != len(table_names):
        dupes = sorted({n for n in table_names if table_names.count(n) > 1})
        raise Failure(f"duplicate table names in TABLES: {', '.join(dupes)}")
    for name, model in models.TABLES:
        # The table name is the snake_case of the class name, so the mapping is never
        # a second thing to remember: PersonIdentifier -> person_identifier.
        expected = re.sub(r"(?<!^)(?=[A-Z])", "_", model.__name__).lower()
        if name != expected:
            raise Failure(
                f"TABLES entry {name!r} holds {model.__name__}, but the convention is "
                f"{expected!r}. Rename the entry so the table name follows the class name."
            )


def check_manifests_declare_licence() -> None:
    """Every source manifest states its licence status.

    The catalog records licence status so a source that cannot be redistributed is
    visible as such rather than quietly missing. An unstated status is the one answer
    that is always wrong.
    """
    import yaml

    manifests = sorted((ROOT / "sources").glob("*.yaml"))
    if not manifests:
        raise Failure("no source manifests found under sources/")
    for path in manifests:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        status = (data.get("licence") or {}).get("status")
        if status not in LICENCE_STATUSES:
            raise Failure(
                f"{path.relative_to(ROOT)}: licence.status is {status!r}; "
                f"declare one of {sorted(LICENCE_STATUSES)} under licence:.status"
            )


def check_recipes_propose_candidates() -> None:
    """Every join recipe names its strategy and outputs a candidate.

    A recipe that could emit a merged identity directly would break the rule that a
    machine proposes and a person decides.
    """
    import yaml

    recipes = sorted((ROOT / "joins").rglob("*.yaml"))
    if not recipes:
        raise Failure("no join recipes found under joins/")
    for path in recipes:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        rel = path.relative_to(ROOT)
        if not data.get("strategy"):
            raise Failure(f"{rel}: declares no strategy — say how it matches")
        if data.get("output") != "candidate":
            raise Failure(
                f"{rel}: output is {data.get('output')!r}; a recipe must declare "
                "output: candidate. Only a human decision may create a link."
            )


def check_no_hardcoded_endpoints() -> None:
    """Source endpoints live in manifests, never in code.

    This is the whole point of the manifest layer: adding a source is a YAML file, not
    a code change, and a URL in a module is where that quietly stops being true.
    """
    pattern = re.compile(r"https?://")
    for path in _source_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            if pattern.search(line):
                raise Failure(
                    f"{path.relative_to(ROOT)}:{lineno}: URL in source code. "
                    "Endpoints belong in the source manifest under sources/."
                )


def check_parameterized_sql() -> None:
    """No f-string or .format() reaches SQL. Parameters only."""
    pattern = re.compile(r"execute\(\s*f[\"']|execute\([^)]*\.format\(")
    for path in _source_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                raise Failure(
                    f"{path.relative_to(ROOT)}:{lineno}: interpolated SQL. "
                    "Use a parameterized query: conn.execute('... WHERE id = ?', [value])."
                )


def check_print_discipline() -> None:
    """Library modules do not print; only the CLI does."""
    for path in _source_files():
        if path.name in PRINT_ALLOWED:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                raise Failure(
                    f"{path.relative_to(ROOT)}:{node.lineno}: print() in a library module. "
                    "Return the data instead; formatting belongs in cli.py."
                )


def check_modules_have_tests() -> None:
    """Every module carries a test file of its own.

    Not a coverage claim — a discoverability one: the next change to a module knows
    where its tests live.
    """
    missing = []
    for path in _source_files():
        stem = path.stem
        if stem in NO_TEST_ALLOWED:
            continue
        if not (TESTS / f"test_{stem}.py").exists():
            missing.append(stem)
    if missing:
        raise Failure(
            f"no test file for: {', '.join(sorted(missing))} — expected tests/test_<module>.py. "
            "Add the test file, or add the module to NO_TEST_ALLOWED with a reason."
        )


FAST_CHECKS = (
    ("schema tables registered", check_tables_registered),
    ("manifests declare licence", check_manifests_declare_licence),
    ("recipes propose candidates", check_recipes_propose_candidates),
    ("no hardcoded endpoints", check_no_hardcoded_endpoints),
    ("parameterized SQL", check_parameterized_sql),
    ("print discipline", check_print_discipline),
    ("modules have tests", check_modules_have_tests),
)


def _run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def run_full_extras() -> list[str]:
    """ruff and pytest, when they are installed. Absent tools are skipped, not failed."""
    problems: list[str] = []
    if _which("ruff"):
        for args, label in (
            (["ruff", "check", "."], "ruff check"),
            (["ruff", "format", "--check", "."], "ruff format"),
        ):
            code, out = _run(args)
            if code != 0:
                problems.append(f"{label} failed:\n{out}")
    code, out = _run(["uv", "run", "pytest", "-q", "--tb=line"])
    if code != 0:
        problems.append(f"pytest failed:\n{out}")
    return problems


def _which(name: str) -> bool:
    import shutil

    return shutil.which(name) is not None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="also run ruff and pytest")
    args = parser.parse_args()

    failures: list[str] = []
    for label, check in FAST_CHECKS:
        try:
            check()
        except Failure as exc:
            print(f"FAIL  {label}")
            print(f"      {exc}")
            failures.append(label)
        except Exception as exc:  # a broken check is a failure, never a silent pass
            print(f"FAIL  {label} (check itself raised)")
            print(f"      {type(exc).__name__}: {exc}")
            failures.append(label)
        else:
            print(f"ok    {label}")

    if args.full:
        for problem in run_full_extras():
            # Print the whole problem, not its first line: the detail IS the fix
            # instruction, and an agent that cannot see it will guess.
            print(f"FAIL  {problem}")
            failures.append(problem)

    if failures:
        print(f"\n{len(failures)} guardrail(s) tripped. Fix them before committing.")
        return 1
    print("\nall guardrails passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
