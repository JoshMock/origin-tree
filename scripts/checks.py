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


#: Non-fatal findings, printed but never failing the gate. Trope detection is a
#: judgement call by design - a report the reviewer reads, not a rule that blocks a
#: commit. Anything that should actually stop a commit belongs in Failure.
WARNINGS: list[str] = []

#: Punctuation that is hard to type on a standard keyboard and usually arrives as a
#: model's writing habit rather than the author's intent: curly quotes, en/em dashes,
#: ellipsis, arrows, non-breaking space.
TYPOGRAPHIC_UNICODE = {
    "\u2018": "left single quote",
    "\u2019": "right single quote",
    "\u201c": "left double quote",
    "\u201d": "right double quote",
    "\u2013": "en dash",
    "\u2014": "em dash",
    "\u2026": "ellipsis",
    "\u2192": "right arrow",
    "\u2190": "left arrow",
    "\u00a0": "non-breaking space",
}


def _source_files() -> list[Path]:
    return sorted(p for p in SRC.glob("*.py") if p.name != "__init__.py")


def check_tables_registered() -> None:
    """Every model is in TABLES, and every TABLES entry is a model.

    A model that exists but is not registered silently has no table, and the insert
    path iterates TABLES - so the rows vanish with no error. That is the failure this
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
            "- it would have no table and its rows would be dropped. Add it to TABLES."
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

    # Recursive on purpose: sources/ is grouped into subdirectories as the catalog
    # grows (newspapers/, censuses/, ...), and a flat glob would silently skip every
    # manifest that moved into one. A skipped manifest is an unchecked licence.
    manifests = sorted((ROOT / "sources").rglob("*.yaml"))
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
            raise Failure(f"{rel}: declares no strategy - say how it matches")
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
    """No f-string or .format() reaches SQL unless marked as schema-sourced.

    The mechanical check must catch both direct interpolation at the execute()
    call site AND interpolation into a local variable that later reaches execute.
    A regex that only looks at the call site misses the second case, which is
    how package.py's schema-sourced identifiers (table names, column names)
    reached execute through a variable and defeated the old regex.

    Schema-sourced identifiers are safe because they come from the canonical
    models, not user input. But the check cannot tell the difference without
    a marker, so the marker is required: a comment ``# SQL_SCHEMA_IDENTIFIERS:
    <reason>`` on the line before the f-string or .format() call. Without the
    marker, the check fails and names the file, line, and fix.
    """
    import ast

    sql_keywords = {"SELECT", "INSERT", "UPDATE", "DELETE", "FROM", "WHERE", "INTO", "VALUES"}

    def _looks_like_sql(node: ast.expr) -> bool:
        """True when the expression contains SQL keywords (case-insensitive)."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return any(kw in node.value.upper() for kw in sql_keywords)
        if isinstance(node, ast.JoinedStr):  # f-string
            for value in node.values:
                if (
                    isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                    and any(kw in value.value.upper() for kw in sql_keywords)
                ):
                    return True
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"
            and node.args
            and isinstance(node.func.value, ast.Constant)
            and isinstance(node.func.value.value, str)
        ):
            return any(kw in node.func.value.value.upper() for kw in sql_keywords)
        return False

    def _is_interpolated(node: ast.expr) -> bool:
        """True when the expression is an f-string or .format() call."""
        if isinstance(node, ast.JoinedStr):
            return True
        return bool(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"
        )

    def _has_schema_marker(source_lines: list[str], lineno: int) -> bool:
        """True when a marker comment precedes the f-string, possibly across
        a multi-line call like ``conn.execute(\\n    f'...')``."""
        # Walk back from the f-string's line looking for the marker, skipping
        # blank lines and opening call syntax (e.g. ``conn.execute(``).
        i = lineno - 2  # 0-indexed line before the f-string
        while i >= 0:
            stripped = source_lines[i].strip()
            if stripped.startswith("# SQL_SCHEMA_IDENTIFIERS:"):
                return True
            if not stripped or stripped.endswith("(") or stripped.endswith(","):
                i -= 1
                continue
            # Hit a non-blank, non-opening line that isn't the marker: stop.
            return False
        return False

    for path in _source_files():
        source = path.read_text(encoding="utf-8")
        source_lines = source.splitlines()
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue

        # Track assignments: variable name -> (node, lineno) for f-strings/format calls
        sql_vars: dict[str, tuple[ast.expr, int]] = {}

        for node in ast.walk(tree):
            # Catch direct f-strings or .format() at execute() call site
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "execute"
                and node.args
                and _looks_like_sql(node.args[0])
                and _is_interpolated(node.args[0])
                and not _has_schema_marker(source_lines, node.args[0].lineno)
            ):
                raise Failure(
                    f"{path.relative_to(ROOT)}:{node.args[0].lineno}: interpolated SQL. "
                    "Use a parameterized query: conn.execute('... WHERE id = ?', [value]). "
                    "If the interpolation uses schema-sourced identifiers (table/column names), "
                    "add a comment '# SQL_SCHEMA_IDENTIFIERS: <reason>' on the line before."
                )

            # Track assignments of f-strings or .format() calls to variables
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Name)
                        and _looks_like_sql(node.value)
                        and _is_interpolated(node.value)
                    ):
                        sql_vars[target.id] = (node.value, node.lineno)

            # Catch variables that reach execute()
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "execute"
                and node.args
                and isinstance(node.args[0], ast.Name)
            ):
                var_name = node.args[0].id
                if var_name in sql_vars:
                    _, sql_lineno = sql_vars[var_name]
                    if not _has_schema_marker(source_lines, sql_lineno):
                        raise Failure(
                            f"{path.relative_to(ROOT)}:{sql_lineno}: interpolated SQL "
                            f"(reaches execute via variable {var_name!r} at line {node.lineno}). "
                            "Use a parameterized query: conn.execute('... WHERE id = ?', [value]). "
                            "If the interpolation uses schema-sourced identifiers (table/column names), "
                            "add a comment '# SQL_SCHEMA_IDENTIFIERS: <reason>' on the line before the f-string."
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

    Not a coverage claim - a discoverability one: the next change to a module knows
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
            f"no test file for: {', '.join(sorted(missing))} - expected tests/test_<module>.py. "
            "Add the test file, or add the module to NO_TEST_ALLOWED with a reason."
        )


def check_git_hooks_enabled() -> None:
    """The review protocol depends on the hooks being active.

    The commit-msg hook enforces the Reviewed-by trailer, and the pre-commit/pre-push
    hooks run the mechanical checks. If core.hooksPath is not set to .githooks, none of
    these run, and the review protocol is silently bypassed. This check warns if the
    hooks are not enabled, so a fresh clone does not slip through without them.
    """
    code, out = _run(["git", "config", "core.hooksPath"])
    if code != 0 or out.strip() != ".githooks":
        WARNINGS.append(
            "git hooks not enabled: run 'git config core.hooksPath .githooks' to activate "
            "the review protocol (commit-msg, pre-commit, pre-push)"
        )


def check_tests_assert_something() -> None:
    """Every test module asserts behaviour.

    A test file that imports the module and asserts nothing passes forever and hides
    the thing it was written to protect. This is the mechanical half of "tests must
    validate real functionality, not that the language works".
    """
    for path in sorted(TESTS.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        asserts = sum(1 for node in ast.walk(tree) if isinstance(node, ast.Assert))
        raises = sum(
            1
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"raises", "fail", "warns"}
        )
        if not asserts and not raises:
            raise Failure(
                f"{path.relative_to(ROOT)}: no assertion and no pytest.raises. "
                "A test that asserts nothing passes forever and protects nothing."
            )


def _pending_files() -> list[Path]:
    """Files with changes not yet committed, as absolute paths.

    Trope reporting is scoped to the diff on purpose: the point is to catch a habit in
    the writing being reviewed, not to nag about punctuation that landed months ago and
    was accepted then. Scoping it to the whole tree would make every review reopen a
    settled style question.
    """
    paths: set[str] = set()
    for args in (
        ["git", "diff", "--cached", "--name-only"],
        ["git", "diff", "--name-only"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ):
        code, out = _run(args)
        if code == 0:
            paths.update(line.strip() for line in out.splitlines() if line.strip())
    return [ROOT / p for p in sorted(paths) if (ROOT / p).suffix == ".py" and (ROOT / p).exists()]


def check_ai_tropes() -> None:
    """Report AI writing habits in the pending change. Advisory, never fatal.

    These are the calls a human should make, so they warn instead of blocking: an
    em dash in a comment is a style question, not a defect. Section dividers and
    trailing whitespace are NOT here - ruff's W rules already fail the gate on those.
    """
    for path in _pending_files():
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(ROOT)
        for lineno, line in enumerate(text.splitlines(), 1):
            for char, name in TYPOGRAPHIC_UNICODE.items():
                if char in line:
                    WARNINGS.append(f"{rel}:{lineno}: {name} - use ASCII punctuation in code")
            # Comments only, and never this file: the pattern below contains its own
            # search terms, so scanning it would be a permanent false positive.
            if path.resolve() != Path(__file__).resolve() and re.search(
                r"(#|//).*\b(TODO|FIXME|XXX)\b", line
            ):
                WARNINGS.append(f"{rel}:{lineno}: leftover marker - resolve it or open a task")
            if re.match(r"^\s*(#|//)\s*[-=*_~]{3,}", line):
                WARNINGS.append(
                    f"{rel}:{lineno}: section divider comment - structure speaks for itself"
                )


def check_manifests_well_formed() -> None:
    """Every manifest declares the fields the tooling reads, and only once.

    ``check_manifests_declare_licence`` asks one question of each file; this asks the
    rest. A manifest missing ``acquisition.urls`` is invisible to the nightly probe, so a
    dead source would keep a healthy badge: that is the silent failure the probe exists to
    prevent, arriving through the manifest instead of the network.

    ``urls: []`` is allowed, because some records really are only readable in a reading
    room. It requires ``acquisition.note`` explaining why, so an empty list is a stated
    fact rather than an omission.
    """
    import yaml

    manifests = sorted((ROOT / "sources").rglob("*.yaml"))
    if not manifests:
        raise Failure("no source manifests found under sources/")
    seen: dict[str, Path] = {}
    for path in manifests:
        rel = path.relative_to(ROOT)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise Failure(f"{rel}: not valid YAML - {exc}") from exc
        if not isinstance(data, dict):
            raise Failure(f"{rel}: top level is a {type(data).__name__}; a manifest is a mapping")
        for field in ("id", "title", "kind", "provider"):
            value = data.get(field)
            if not isinstance(value, str) or not value.strip():
                raise Failure(
                    f"{rel}: {field} is missing or empty; every manifest declares {field}"
                )
        source_id = data["id"]
        # Case-insensitive: the CLI matches ids with ``==`` on the stored string, so
        # ``vermont-vital`` and ``Vermont-Vital`` would both be valid lookups but point at
        # different manifests - the kind of ambiguity a uniqueness check exists to prevent.
        key = source_id.lower()
        if key in seen:
            raise Failure(
                f"{rel}: id {source_id!r} collides with "
                f"{seen[key].relative_to(ROOT)}; ids address sources in the catalog and the "
                "CLI, so they must be unique (case-insensitive)"
            )
        seen[key] = path

        acquisition = data.get("acquisition")
        if not isinstance(acquisition, dict):
            raise Failure(f"{rel}: acquisition is missing; it declares method and urls")
        if not acquisition.get("method"):
            raise Failure(
                f"{rel}: acquisition.method is missing; name how the data is reached "
                "(api, bulk_download, scrape, manual)"
            )
        urls = acquisition.get("urls")
        if urls is None:
            raise Failure(
                f"{rel}: acquisition.urls is missing. Declare the URLs the probe should check, "
                "or urls: [] plus an acquisition.note saying why nothing is checkable"
            )
        if not isinstance(urls, list):
            raise Failure(f"{rel}: acquisition.urls is a {type(urls).__name__}; it is a list")
        if not urls and not str(acquisition.get("note") or "").strip():
            raise Failure(
                f"{rel}: acquisition.urls is empty and nothing says why. Add acquisition.note "
                "explaining that the records are not reachable at a URL, or the empty list reads "
                "as an unfinished entry"
            )
        for url in urls:
            if not isinstance(url, str) or not url.startswith(("http://", "https://")):
                raise Failure(
                    f"{rel}: acquisition.urls holds {url!r}; every entry is an http(s) URL"
                )
            # A parameterised URL answers 400 to the probe's bare request, so a working
            # source wears a dead badge. Templates belong in the adapter's call or a comment.
            if any(marker in url for marker in ("{", "}", "<", ">")):
                raise Failure(
                    f"{rel}: {url!r} is a URL template. The probe sends a bare request and a "
                    "parameterised URL answers 400, so the source would be reported dead. "
                    "Declare the bare endpoint and keep the template in a comment or the adapter"
                )

        licence = data.get("licence")
        if not isinstance(licence, dict):
            raise Failure(f"{rel}: licence is missing; it declares status and terms")


def _cli_subcommands() -> list[str]:
    """Read the subcommand names out of cli.py's parser construction.

    Running ``genealogy --help`` would be the behavioural version, but checks.py runs on
    every commit and the CLI imports DuckDB; parsing the source keeps the gate at a
    fraction of a second. The parser is built in one function with one ``add_parser`` call
    per command, so this is a faithful reading of what the CLI offers.
    """
    import ast

    tree = ast.parse((SRC / "cli.py").read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_parser"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            names.append(str(node.args[0].value))
    return names


def check_readme_matches_cli() -> None:
    """README documents every subcommand, and states the catalog's real size.

    The repo's rule is that README reflects repo state in the same commit as the change.
    A written note cannot enforce that; this can. A subcommand nobody documents is a
    feature nobody can find, and a stale source count is the first sign the README has
    started describing an older repo.
    """
    # Collapse line breaks before searching: README wraps at 100 columns, so a command
    # name straddles a newline and a raw substring search reports a documented command as
    # missing. nyc-burials was the false positive that produced this line.
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    # A trailing character class rather than a trailing space: a command often ends a
    # sentence ("... and genealogy report."), and "person" must not be satisfied by the
    # substring inside "persons".
    missing = [
        name
        for name in _cli_subcommands()
        if not re.search(rf"genealogy\s+{re.escape(name)}(?![a-z-])", readme)
    ]
    if missing:
        raise Failure(
            "README.md does not document these subcommands: "
            + ", ".join(missing)
            + ". Add them to the README in the same commit that adds the command"
        )

    source_count = len(sorted((ROOT / "sources").rglob("*.yaml")))
    stated = re.search(r"(\d+)\s+catalogued sources", readme)
    if stated is None:
        raise Failure(
            "README.md states no catalog size. Add a sentence like 'The catalog holds 50 "
            "catalogued sources.' so a stale count is detectable"
        )
    if int(stated.group(1)) != source_count:
        raise Failure(
            f"README.md says {stated.group(1)} catalogued sources; sources/ holds {source_count}. "
            "Update the sentence in the same commit that adds or removes a manifest"
        )


FAST_CHECKS = (
    ("schema tables registered", check_tables_registered),
    ("manifests well formed", check_manifests_well_formed),
    ("readme matches cli", check_readme_matches_cli),
    ("manifests declare licence", check_manifests_declare_licence),
    ("recipes propose candidates", check_recipes_propose_candidates),
    ("no hardcoded endpoints", check_no_hardcoded_endpoints),
    ("parameterized SQL", check_parameterized_sql),
    ("print discipline", check_print_discipline),
    ("modules have tests", check_modules_have_tests),
    ("tests assert something", check_tests_assert_something),
    ("git hooks enabled", check_git_hooks_enabled),
    ("ai tropes (advisory)", check_ai_tropes),
)


def _run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def check_dependency_audit() -> None:
    """Audit the locked dependency set for known advisories.

    Deliberately in --full (pre-push), not the fast path: it reaches the network, and a
    pre-commit hook that needs the network gets bypassed. This project's uv has no audit
    subcommand, so the lock is exported and pip-audit runs through uvx.
    """
    if not _which("uvx"):
        WARNINGS.append("dependency audit skipped: uvx not found, so advisories were not checked")
        return
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        requirements = Path(tmp) / "requirements.txt"
        code, out = _run(
            ["uv", "export", "--no-emit-project", "--no-hashes", "-o", str(requirements)]
        )
        if code != 0:
            raise Failure(f"dependency audit could not export the lock:\n{out}")
        code, out = _run(["uvx", "pip-audit", "-r", str(requirements)])
        if code != 0:
            raise Failure(f"dependency audit found advisories:\n{out}")


def run_full_extras() -> list[str]:
    """ruff, pytest and the dependency audit. Absent tools are skipped, not failed."""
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
    # The dependency audit is a hard check: known vulnerabilities must block a push.
    # A missing uvx is a warning, not a failure: the gate must stay usable on a machine
    # with no network.
    try:
        check_dependency_audit()
    except Failure as exc:
        problems.append(str(exc))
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

    if WARNINGS:
        print(f"\n{len(WARNINGS)} advisory finding(s), none blocking:")
        for warning in WARNINGS:
            print(f"  warn  {warning}")

    if failures:
        print(f"\n{len(failures)} guardrail(s) tripped. Fix them before committing.")
        return 1
    print("\nall guardrails passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
