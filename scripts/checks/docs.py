"""Gate: the README and docs/ document every subcommand the CLI offers."""
from __future__ import annotations

import ast
import re

from . import ROOT, SRC, Failure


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
    subcommand counts as documented when it appears in either place, so the quality gate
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
