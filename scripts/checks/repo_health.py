"""Gates about the repository itself: test layout, hooks, and advisory tropes."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from . import (
    NO_TEST_ALLOWED,
    ROOT,
    TESTS,
    TYPOGRAPHIC_UNICODE,
    WARNINGS,
    Failure,
    _run,
    _source_files,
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
