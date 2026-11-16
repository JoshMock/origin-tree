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

from genealogy.manifest import problems, urls_of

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


def _manifests_added_since_main() -> list[Path]:
    """Manifests this branch adds relative to ``origin/main``.

    Empty when git cannot answer (no ``origin/main`` ref, not a checkout): the stricter
    licence rule below guards what a discovery run adds, and a tree without history cannot
    tell a new manifest from a catalogued one. Failing open here is deliberate - the check
    exists to stop a new entry arriving without evidence, not to block every commit in a
    checkout that never fetched the base ref.
    """
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", "--diff-filter=A", "origin/main", "--", "sources"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return []
    return [ROOT / name for name in result.stdout.splitlines() if name.endswith(".yaml")]


def check_manifest_ids_match_filenames() -> None:
    """A manifest's ``id`` is its filename: hyphens in the file, underscores in the id.

    The CLI addresses a source by id and a reader finds the file by name; when the two
    disagree, searching for the id does not find the manifest that carries it.
    """
    import yaml

    for path in sorted((ROOT / "sources").rglob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        expected = path.stem.replace("-", "_")
        actual = str(data.get("id") or "")
        if actual != expected:
            raise Failure(
                f"{path.relative_to(ROOT)}: id is {actual!r} but the filename implies "
                f"{expected!r}. The id must match the filename with hyphens replaced by "
                "underscores so a lookup by id finds the manifest"
            )


#: Ways a note can say the provider publishes no licence, as opposed to paraphrasing one.
_NO_LICENCE = re.compile(
    r"\b(?:no (?:explicit )?licen[cs]e|not (?:stated|published)|none (?:stated|published)"
    r"|unpublished|unstated|absent|missing)\b",
    re.I,
)


def check_new_licences_cite_evidence() -> None:
    """A newly added ``needs-check`` manifest quotes its licence or says there is none.

    ``needs-check`` means a person must look before the source is trusted; a note that only
    paraphrases gives that person nothing to check against. The rule applies to manifests this
    branch *adds*, not the forty already catalogued: rewriting settled entries is a separate,
    reviewed change. A quoted excerpt starts with a quotation mark.
    """
    import yaml

    for path in _manifests_added_since_main():
        rel = path.relative_to(ROOT)
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        licence = data.get("licence") or {}
        if licence.get("status") != "needs-check":
            continue
        note = " ".join(str(licence.get("note") or "").split())
        if note.startswith(('"', "'", "\u201c")) or _NO_LICENCE.search(note):
            continue
        raise Failure(
            f"{rel}: licence.status is needs-check but licence.note neither quotes the "
            "licence nor says it is absent. Quote a short excerpt of the terms you fetched, "
            "or state in words that the provider publishes none"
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

    A URL in code is not always an endpoint. XML namespace identifiers are fixed by the
    standard they belong to and are never fetched, so a source manifest cannot hold them.
    Those lines carry an ``ENDPOINT_EXEMPT: <reason>`` marker. The reason is required
    because the marker is the one way past this check, and an unexplained one is how the
    check stops being true.
    """
    pattern = re.compile(r"https?://")
    for path in _source_files():
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            if not pattern.search(line):
                continue
            marker = "ENDPOINT_EXEMPT:"
            if marker in line and line.split(marker, 1)[1].strip():
                continue
            raise Failure(
                f"{path.relative_to(ROOT)}:{lineno}: URL in source code. "
                "Endpoints belong in the source manifest under sources/. A fixed "
                "namespace URI is exempt with a trailing ``ENDPOINT_EXEMPT: <reason>``."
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
        raw_urls = acquisition.get("urls")
        if raw_urls is None:
            raise Failure(
                f"{rel}: acquisition.urls is missing. Declare the URLs the probe should check, "
                "or urls: [] plus an acquisition.note saying why nothing is checkable"
            )
        if not isinstance(raw_urls, list):
            raise Failure(f"{rel}: acquisition.urls is a {type(raw_urls).__name__}; it is a list")
        if not raw_urls and not str(acquisition.get("note") or "").strip():
            raise Failure(
                f"{rel}: acquisition.urls is empty and nothing says why. Add acquisition.note "
                "explaining that the records are not reachable at a URL, or the empty list reads "
                "as an unfinished entry"
            )
        # The shape rules live in genealogy.manifest so the probe, the adapters and this
        # check cannot disagree about what a URL entry is. Each entry is a mapping carrying
        # url and a type from the closed set, because a bare string leaves every reader to
        # guess whether a URL answers a program or a person.
        for problem in problems(data):
            raise Failure(f"{rel}: {problem}")
        for entry in urls_of(data):
            # A parameterised URL answers 400 to the probe's bare request, so a working
            # source wears a dead badge. Templates belong in the adapter's call or a comment.
            if any(marker in entry["url"] for marker in ("{", "}", "<", ">")):
                raise Failure(
                    f"{rel}: {entry['url']!r} is a URL template. The probe sends a bare request "
                    "and a parameterised URL answers 400, so the source would be reported dead. "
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


def _documented_text() -> str:
    """The README plus every markdown file under docs/, whitespace-collapsed.

    The README is a landing page; the command and flag reference lives in docs/. A
    subcommand counts as documented when it appears in either place, so the guardrail
    still fails when a new subcommand reaches neither.
    """
    paths = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]
    return " ".join("\n".join(p.read_text(encoding="utf-8") for p in paths).split())


def check_readme_matches_cli() -> None:
    """The README and docs/ document every subcommand.

    The repo's rule is that the documentation reflects repo state in the same commit as
    the change. A written note cannot enforce that; this can. A subcommand nobody
    documents is a feature nobody can find. Catalog counts are deliberately not checked:
    the hub's registry index is the authoritative count, and a typed number in prose goes
    stale the moment a manifest lands.
    """
    # Collapse line breaks before searching: README wraps at 100 columns, so a command
    # name straddles a newline and a raw substring search reports a documented command as
    # missing. nyc-burials was the false positive that produced this line.
    readme = _documented_text()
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
            "README.md and docs/ do not document these subcommands: "
            + ", ".join(missing)
            + ". Document them in the same commit that adds the command"
        )


#: The keys ``src/genealogy/search.py`` reads out of a manifest's ``search:`` block. A
#: missing key is a KeyError after the network request, which is the expensive place to
#: find out; the contract is cheap to state and cheap to check at commit time.
SEARCH_CONTRACT_KEYS = ("url", "params", "results_path", "record_kind", "fields")

#: Placeholders the engine substitutes. Anything else survives into the request and the
#: API answers a well-formed envelope with zero results, which reads as "no mentions" -
#: the silent-empty failure the engine raises on at run time. Catching it here means the
#: commit that introduces it fails instead of the first live search.
SEARCH_PLACEHOLDERS = ("{name}", "{row_cap}", "{year_start}", "{year_end}")

#: A manifest path a module or docstring names, e.g. ``sources/wikidata.yaml``. The
#: backticked form in a docstring counts: an adapter's docstring saying "driven by X" is a
#: claim about the repo, and a renamed manifest leaves it pointing at nothing.
MANIFEST_REFERENCE_RE = re.compile(r"""["'`]((?:sources|joins)/[^"'`*<>]+\.yaml)["'`]""")


def check_search_blocks_declare_contract() -> None:
    """A manifest with a ``search:`` block supplies the whole engine contract.

    ``search.py`` is generic on purpose: adding a source is a data change. The price is
    that a manifest missing one key fails at run time, mid-request, with a KeyError that
    names nothing useful. This states the contract up front and names the missing field.
    """
    import yaml

    for path in sorted((ROOT / "sources").rglob("*.yaml")):
        rel = path.relative_to(ROOT)
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict) or "search" not in data:
            continue
        block = data["search"]
        if not isinstance(block, dict):
            raise Failure(f"{rel}: search is a {type(block).__name__}; it is a mapping")
        # A form-driven source (FreeBMD posts a multipart form and parses HTML) declares
        # ``form_url`` instead of ``url`` and has its own adapter; the generic JSON engine
        # never reads it. Everything else with a ``search:`` block is the engine's.
        if "form_url" in block:
            continue
        for key in SEARCH_CONTRACT_KEYS:
            if key not in block:
                raise Failure(
                    f"{rel}: search.{key} is missing. The generic engine reads "
                    f"{', '.join(SEARCH_CONTRACT_KEYS)}; a manifest without them fails "
                    "at run time with a KeyError instead of here"
                )
        fields = block["fields"]
        if not isinstance(fields, dict):
            raise Failure(f"{rel}: search.fields is a {type(fields).__name__}; it is a mapping")
        for key in ("record_key", "title"):
            if not str(fields.get(key) or "").strip():
                raise Failure(
                    f"{rel}: search.fields.{key} is missing; every record needs the source's "
                    "own identifier and a title to cite it by"
                )
        # A citation needs a link. Either the source hands one back per result (``fields.url``)
        # or the manifest builds one from a field (``search.url_template``).
        if (
            not str(fields.get("url") or "").strip()
            and not str(block.get("url_template") or "").strip()
        ):
            raise Failure(
                f"{rel}: search declares neither fields.url nor search.url_template. A mention "
                "the reader cannot click is not a citation; declare one"
            )
        params = block["params"]
        if not isinstance(params, dict) or not params:
            raise Failure(f"{rel}: search.params is empty; the request needs at least the name")
        for name, value in params.items():
            text = value if isinstance(value, str) else " ".join(str(v) for v in value or [])
            for placeholder in re.findall(r"\{[a-z_]+\}", text):
                if placeholder not in SEARCH_PLACEHOLDERS:
                    raise Failure(
                        f"{rel}: search.params.{name} uses {placeholder}, which the engine does "
                        f"not substitute. Allowed: {', '.join(SEARCH_PLACEHOLDERS)}. An unfilled "
                        "placeholder is sent literally and the API answers zero results"
                    )
        # response_format is optional (defaults to json) but if declared must be one the
        # engine reads; a typo survives into the request and raises at run time.
        response_format = block.get("response_format")
        if response_format is not None and str(response_format).strip().lower() not in (
            "json",
            "sru",
        ):
            raise Failure(
                f"{rel}: search.response_format is {response_format!r}; the engine reads "
                "'json' or 'sru'. A value the engine does not recognise raises at run time"
            )


def _is_pattern_not_path(line: str, match: re.Match[str]) -> bool:
    """True when a quoted manifest-shaped string is a regex pattern, not a path reference.

    Its own function so the two signals can be tested directly. The check it serves decides
    whether a module points at a manifest that is really there, so a skip that is too eager
    costs more than the false failure that prompted it.

    Known limit, deliberately taken: a manifest path written as a raw string
    (``Path(r"sources/x.yaml")``) is indistinguishable from a pattern by its prefix alone and
    is treated as one. Nothing in this repo writes a path that way, and the alternative - a
    skip based on which punctuation characters the path holds - is what let a deleted
    ``roll(1).yaml`` through. If a raw-string path is ever written here, widen this by
    requiring a regex construct inside the literal rather than a prefix alone.
    """
    quote = line[match.start() : match.start() + 1]
    if quote in ('"', "'") and line[: match.start()].endswith(("r", "R")):
        return True
    return "\\" in match.group(1)


def check_manifest_references_exist() -> None:
    """Every manifest path a module or docstring names points at a file that exists.

    An adapter's default manifest is a claim that the manifest is there. A rename or a move
    leaves the claim false and the adapter broken at the first invocation, which is usually
    after the commit that broke it.

    A regex that describes manifest paths is not such a claim, so a match is skipped when it
    is provably a pattern rather than a path. Two signals count as proof, and both are facts
    about the source line rather than guesses about its contents:

    * the string is a raw literal (``r"sources/...``), which is how a pattern is written;
    * the matched text contains a backslash, which no manifest path here does and which
      every regex escape sequence does.

    A path is otherwise taken at face value even when it holds regex punctuation, so a real
    reference like ``sources/us/land/roll(1).yaml`` is still reported after a rename. An
    earlier version of this skip rejected any match holding any one regex metacharacter,
    which let exactly that reference through unnoticed.
    """
    missing: list[str] = []
    for path in _source_files():
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            for match in MANIFEST_REFERENCE_RE.finditer(line):
                if _is_pattern_not_path(line, match):
                    continue
                target = ROOT / match.group(1)
                if not target.exists():
                    missing.append(f"{path.name}:{lineno} names {match.group(1)}")
    if missing:
        raise Failure(
            "these modules name a manifest that does not exist:\n  "
            + "\n  ".join(missing)
            + "\nFix the path or add the manifest; a module pointing at nothing fails at the "
            "first invocation, not at commit time"
        )


#: Ceiling for one demo report render, in seconds. Josh's call - this is the proposal, not
#: a ratified number: 2x the measured baseline of 0.43s, rounded up to leave room for a
#: slow laptop under load. Raise it here if a real machine trips it; do not delete it.
REPORT_RENDER_BUDGET_SECONDS = 2.0


def _genealogy(*args: str) -> tuple[int, str]:
    code, out = _run(["uv", "run", "genealogy", *args])
    return code, out


def _demo_subject_id(db_path: Path) -> str:
    """The person the demo renders: most assertions, tie-broken by id.

    The same query the Makefile uses. Duplicating it is the point - if the two drift, this
    check compares against a report about a different person and fails for the wrong reason.
    """
    import duckdb

    conn = duckdb.connect(str(db_path), read_only=True)
    try:
        row = conn.execute(
            "SELECT subject_id FROM assertion GROUP BY subject_id ORDER BY count(*) DESC, subject_id LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    return row[0] if row else ""


def _table_counts(db_path: Path) -> tuple[dict[str, int], list[str]]:
    import duckdb

    conn = duckdb.connect(str(db_path), read_only=True)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT table_name FROM information_schema.tables ORDER BY table_name"
            ).fetchall()
        ]
        counts = {
            name: conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in tables
        }
        people = sorted(
            row[0]
            for row in conn.execute("SELECT person_id FROM person ORDER BY person_id").fetchall()
        )
    finally:
        conn.close()
    return counts, people


def check_ingest_is_idempotent_and_reports_reproduce() -> None:
    """Rebuild the demo twice from the cached GEDCOM and compare against the committed pair.

    Two silent failures this catches. A double ingest that duplicates rows passes every
    other check, because nothing else re-runs an ingest and looks. A committed
    ``demo/report.md`` that no longer matches what the code renders means the artifact a
    stranger reads is describing an older repo - and the in-process byte-identical test
    only compares two renders in the same run, so it cannot see either.

    Skips with a warning when the GEDCOM is not cached: the file is fetched at build time,
    never vendored, so a fresh clone without a ``make demo`` has nothing to ingest. The
    demo target runs this path anyway.
    """
    gedcom = ROOT / ".cache" / "demo" / "waugh.ged"
    if not gedcom.exists():
        WARNINGS.append(
            "idempotency/reproducibility check skipped: .cache/demo/waugh.ged is not fetched "
            "(run `make demo` once to create it)"
        )
        return

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "check.duckdb"
        for args in (
            ("init", "--database", str(db_path)),
            (
                "ingest",
                "--gedcom",
                str(gedcom),
                "--source-id",
                "waugh-ged",
                "--database",
                str(db_path),
            ),
        ):
            code, out = _genealogy(*args)
            if code != 0:
                raise Failure(f"`genealogy {args[0]}` failed while rebuilding the demo:\n{out}")

        first_counts, first_people = _table_counts(db_path)
        code, out = _genealogy(
            "ingest",
            "--gedcom",
            str(gedcom),
            "--source-id",
            "waugh-ged",
            "--database",
            str(db_path),
        )
        if code != 0:
            raise Failure(f"the second `genealogy ingest` failed:\n{out}")
        second_counts, second_people = _table_counts(db_path)
        if first_counts != second_counts or first_people != second_people:
            raise Failure(
                "ingesting the same GEDCOM twice changed the database, so ingest is not "
                f"idempotent.\n  first:  {first_counts}\n  second: {second_counts}\n"
                "A re-run must be a no-op; check the primary keys in schema.PRIMARY_KEYS "
                "and the ON CONFLICT clause in ingest.insert()"
            )

        person_id = _demo_subject_id(db_path)
        rendered: dict[str, Path] = {}
        for suffix, extra in (("md", ()), ("html", ("--format", "html"))):
            out_path = Path(tmp) / f"report.{suffix}"
            code, out = _genealogy(
                "report", person_id, *extra, "--database", str(db_path), "--out", str(out_path)
            )
            if code != 0:
                raise Failure(f"`genealogy report --format {suffix}` failed:\n{out}")
            rendered[suffix] = out_path

        for suffix in ("md", "html"):
            committed = ROOT / "demo" / f"report.{suffix}"
            if not committed.exists():
                raise Failure(
                    f"demo/report.{suffix} is missing. Run `make demo` and commit the artifact "
                    "the README points readers at"
                )
            if committed.read_bytes() != rendered[suffix].read_bytes():
                raise Failure(
                    f"demo/report.{suffix} does not match a fresh render, so the committed "
                    "artifact describes an older repo. Run `make demo` and commit the result in "
                    "the same commit as the change that altered it"
                )


def check_report_render_budget() -> None:
    """One demo report render stays inside the stated ceiling.

    A ceiling only earns its place if it is measured on the real artifact, so this renders
    the demo report from a rebuilt database and times it. The 50-URL probe is not timed
    here: it needs the network and 50 requests, which a pre-push gate cannot afford.
    """
    gedcom = ROOT / ".cache" / "demo" / "waugh.ged"
    if not gedcom.exists():
        WARNINGS.append(
            "performance budget skipped: .cache/demo/waugh.ged is not fetched (run `make demo`)"
        )
        return

    import tempfile
    import time

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "budget.duckdb"
        _genealogy("init", "--database", str(db_path))
        code, out = _genealogy(
            "ingest",
            "--gedcom",
            str(gedcom),
            "--source-id",
            "waugh-ged",
            "--database",
            str(db_path),
        )
        if code != 0:
            raise Failure(f"`genealogy ingest` failed while measuring the budget:\n{out}")
        person_id = _demo_subject_id(db_path)

        elapsed: dict[str, float] = {}
        for suffix, extra in (("md", ()), ("html", ("--format", "html"))):
            out_path = Path(tmp) / f"report.{suffix}"
            started = time.perf_counter()
            code, out = _genealogy(
                "report", person_id, *extra, "--database", str(db_path), "--out", str(out_path)
            )
            elapsed[suffix] = time.perf_counter() - started
            if code != 0:
                raise Failure(f"`genealogy report --format {suffix}` failed:\n{out}")

    slow = {
        suffix: seconds
        for suffix, seconds in elapsed.items()
        if seconds > REPORT_RENDER_BUDGET_SECONDS
    }
    if slow:
        detail = ", ".join(f"{suffix} {seconds:.2f}s" for suffix, seconds in slow.items())
        raise Failure(
            f"demo report render exceeded the {REPORT_RENDER_BUDGET_SECONDS:.1f}s ceiling: {detail}. "
            "Either the render regressed or the ceiling is wrong - find out which before raising "
            "REPORT_RENDER_BUDGET_SECONDS in scripts/checks.py"
        )


def check_mention_predicates_render() -> None:
    """A manifest's ``mention_predicate`` must be one the report can label.

    A predicate the renderer has no label for still prints, so the failure is
    quiet: a source's hits would appear in the report under their raw predicate
    instead of in the section that tells the reader what they are. Worse, a typo
    in ``name_lead`` would put unreviewed name matches back among the citations,
    which is the one thing this gate exists to prevent.

    The allowed set is read from the renderer's own label table rather than
    repeated here, so adding a predicate means adding it where it is rendered.
    """
    import yaml

    from genealogy.query import _LABELS

    manifests = sorted((ROOT / "sources").rglob("*.yaml"))
    checked = 0
    for path in manifests:
        rel = path.relative_to(ROOT)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise Failure(f"{rel}: not valid YAML - {exc}") from exc
        if not isinstance(data, dict):
            continue
        schema = data.get("schema") or {}
        if not isinstance(schema, dict):
            continue
        declared = schema.get("mention_predicate")
        if declared is None:
            continue
        checked += 1
        if declared not in _LABELS:
            allowed = ", ".join(sorted(_LABELS))
            raise Failure(
                f"{rel}: mention_predicate {declared!r} has no label in genealogy.query._LABELS, "
                f"so the report cannot say what the claim is. Known predicates: {allowed}"
            )
        search = data.get("search") or {}
        serves_generic_engine = isinstance(search, dict) and bool(search.get("endpoint"))
        if declared == "mentioned_in" and serves_generic_engine:
            raise Failure(
                f"{rel}: this manifest is served by the generic search engine (it declares "
                "search.endpoint) and also declares 'mentioned_in'. The engine matches a name in "
                "the source's index without reading the record, so its hits are name leads - "
                "declare 'name_lead', or give the source a purpose-built adapter that reads the "
                "record the way FreeBMD and Chronicling America do"
            )
    if checked == 0:
        raise Failure(
            "no manifest declares mention_predicate; every searchable source states what its "
            "hits claim instead of inheriting a default nobody sees"
        )


def _derived_review_text(stem: str) -> str | None:
    path = ROOT / "reviews" / "ocr" / f"{stem}.txt"
    return path.read_text(encoding="utf-8") if path.is_file() else None


def check_review_claims_trace_to_subject() -> None:
    """Every claim in a review file is about the person the file names.

    A reader can quote a page perfectly and still attach the sentence to the wrong
    person: on a multi-column newspaper page the OCR string order interleaves the
    columns, so a neighbouring death notice arrives in the middle of the subject's
    obituary. That happened here: claim `obit-1852-09-08-4` quoted the Masonic
    funeral of a stranger, and no check caught it, because the quote was verbatim.

    So a claim whose quote does not name the subject must sit within a few words
    after a place where the page does name them. A claim marked `reject` is left
    alone: a person has read the page and ruled, and re-reporting it every run
    teaches the reader to ignore this check.

    The rule reads the derived OCR text committed beside each review file, never
    the network: a pre-push gate that reaches loc.gov makes every push depend on
    loc.gov answering. A review file with no derived text is a failure rather than
    a skip: a skipped review file is an unchecked one.
    """
    import yaml

    from genealogy.review import unmet_review_requirements

    review_dir = ROOT / "reviews"
    pairs: list[tuple[str, dict]] = []
    malformed: list[str] = []
    for path in sorted(review_dir.glob("*.yaml")):
        label = str(path.relative_to(ROOT))
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as error:
            malformed.append(
                f"{label}: not valid YAML, so its claims were not checked: {error}. "
                "Fix the file rather than the check."
            )
            continue
        if data is not None and not isinstance(data, dict):
            malformed.append(
                f"{label}: a review file is a mapping with page/subject/claims, not "
                f"{type(data).__name__}; its claims were not checked."
            )
            continue
        pairs.append((label, data or {}))
    if malformed:
        # Reported rather than raised from inside the loop: the reader needs to know
        # which file is broken, not just that one of them is.
        raise Failure("\n".join(malformed))
    if not pairs:
        # An empty reviews/ is a legitimate state (the artifact arrives with the
        # extraction task), so this check simply has nothing to say.
        return
    problems = unmet_review_requirements(
        pairs, lambda label: _derived_review_text(Path(label).stem)
    )
    if problems:
        raise Failure("\n".join(problems))


#: Words for machine harvesting. Paired with a prohibition below, because either half
#: alone says nothing: "no" opens half the clauses of a terms-of-use page, and "scraping"
#: appears in the clauses that allow it as readily as in the ones that ban it.
_HARVESTING = r"(?:scrap\w*|crawl\w*|harvest\w*|mass[- ]download\w*)"

#: A prohibition on harvesting, in the orders English puts it: "No unauthorized mass
#: downloading or scraping into any format", and "mass downloading ... is not permitted".
#: Only verbs that assert a prohibition are listed, never bare "not", because a note may
#: say "could not be crawled" about a probe rather than about the terms. "unauthorized" is
#: deliberately absent too: it opens a sentence that refuses harvesting and one that grants
#: it with a key, while "No unauthorized ..." is caught by the "no" in front of it.
_PROHIBITS_HARVESTING = re.compile(
    rf"\b(?:no|never|without|must not|may not|cannot|shall not"
    rf"|do(?:es|did)? not|prohibit\w*|forbid\w*|forbidden|ban\w*)"
    rf"\s+(?:\w+\s+){{0,3}}{_HARVESTING}\b"
    rf"|\b{_HARVESTING}\b(?:\s+\w+){{0,4}}\s+(?:is|are|may be|was|were|must be)\s+"
    rf"(?:not\s+(?:permitted|allowed)|prohibited|forbidden|banned|restricted)",
    re.I,
)

#: The same words read the other way: "the terms do not prohibit crawling" grants what the
#: pattern above refuses, and the two share every word they match on. Removed before that
#: pattern runs so permission is never reported as a prohibition.
_PERMITS_HARVESTING = re.compile(
    r"\b(?:do|does|did)\s+not\s+(?:prohibit|forbid|ban)\w*"
    r"|\b(?:do|does|did) n't\s+(?:prohibit|forbid|ban)\w*"
    r"|\bnot\s+(?:prohibited|forbidden|banned)\b",
    re.I,
)


def check_new_manifests_match_declared_method() -> None:
    """A manifest the branch adds must not quote terms its own declared method breaches.

    ``licence`` says what may be done with a source; ``acquisition.method`` says how this
    project reaches it, and the second can contradict the first with every URL still
    answering. Two collections whose terms state "no mass downloading or scraping into any
    format" were catalogued with ``method: scrape`` in one week's discovery run: the page
    answers 403, the probe badge is honest, and the method beside it records work the terms
    forbid.

    Only manifests the branch adds are held to the rule. The settled catalog holds entries
    this check would rewrite, and rewriting those is a separate, reviewed change.

    What it cannot see: a ban stated on a page the manifest only links to. It reads the note
    the manifest itself carries, which is the copy a reviewer is shown.
    """
    import yaml

    for path in _manifests_added_since_main():
        rel = path.relative_to(ROOT)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise Failure(f"{rel}: not valid YAML - {exc}") from exc
        acquisition = data.get("acquisition") or {}
        if str(acquisition.get("method") or "") != "scrape":
            continue
        note = " ".join(str((data.get("licence") or {}).get("note") or "").split())
        if not _PROHIBITS_HARVESTING.search(_PERMITS_HARVESTING.sub("", note)):
            continue
        raise Failure(
            f"{rel}: acquisition.method is scrape but licence.note quotes terms that "
            "forbid harvesting. The terms govern over what a request gets away with: "
            "declare method: manual and say in the manifest's own comment why the records "
            "are read by a person, or quote the permission that makes scraping lawful"
        )


FAST_CHECKS = (
    ("schema tables registered", check_tables_registered),
    ("search blocks declare contract", check_search_blocks_declare_contract),
    ("review claims trace to subject", check_review_claims_trace_to_subject),
    ("manifest references exist", check_manifest_references_exist),
    ("manifests well formed", check_manifests_well_formed),
    ("mention predicates render", check_mention_predicates_render),
    ("readme matches cli", check_readme_matches_cli),
    ("manifests declare licence", check_manifests_declare_licence),
    ("new licences cite evidence", check_new_licences_cite_evidence),
    ("new methods honour their terms", check_new_manifests_match_declared_method),
    ("manifest ids match filenames", check_manifest_ids_match_filenames),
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


#: Checks that rebuild a database and render an artifact. They take seconds rather than
#: milliseconds and need the demo GEDCOM, so they run in --full (pre-push), not the fast
#: pre-commit path. Each skips with a warning when its input is not fetched.
FULL_CHECKS = (
    ("ingest idempotent and reports reproduce", check_ingest_is_idempotent_and_reports_reproduce),
    ("report render budget", check_report_render_budget),
)


def run_full_extras() -> list[str]:
    """ruff, pytest and the dependency audit. Absent tools are skipped, not failed."""
    problems: list[str] = []
    for label, check in FULL_CHECKS:
        try:
            check()
        except Failure as exc:
            problems.append(f"{label}: {exc}")
        except Exception as exc:  # a broken check is a failure, never a silent pass
            problems.append(f"{label} (check itself raised): {type(exc).__name__}: {exc}")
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
