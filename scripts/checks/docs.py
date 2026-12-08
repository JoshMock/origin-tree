"""Gates about the documentation: CLI coverage and the published site's nav."""

from __future__ import annotations

import ast
import re
import sys
import tempfile

from . import ROOT, SRC, Failure, _run


def _cli_subcommands() -> list[str]:
    """Read the subcommand names out of cli.py's parser construction.

    Running ``genealogy --help`` would be the behavioural version, but checks.py runs on
    every commit and the CLI imports DuckDB; parsing the source keeps the gate at a
    fraction of a second. The parser is built in one function with one ``add_parser`` call
    per command, so this is a faithful reading of what the CLI offers.
    """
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


def check_date_precision_vocabulary() -> None:
    """Every date precision the parser can emit is listed in the schema reference.

    ``dates.PRECISIONS`` is the code's vocabulary; ``docs/reference/schema-reference.md``
    repeats it for a reader. A value added to one and not the other is a claim nobody can
    look up, and the event table is the only place the full set is shown. Mirrors
    ``check_readme_matches_cli``: the document is the contract, so a machine keeps them equal.
    """
    from genealogy.dates import PRECISIONS

    page = (ROOT / "docs" / "reference" / "schema-reference.md").read_text(encoding="utf-8")
    row = next((line for line in page.splitlines() if line.startswith("| `date_precision`")), "")
    if not row:
        raise Failure("docs/reference/schema-reference.md has no `date_precision` row to check")
    missing = sorted(value for value in PRECISIONS if f"`{value}`" not in row)
    if missing:
        raise Failure(
            "docs/reference/schema-reference.md does not list these date_precision values: "
            + ", ".join(missing)
            + ". Add them to the event table's date_precision row in the same commit"
        )


def _nav_paths(nav: object) -> set[str]:
    """Every documentation path a nav tree names.

    A MkDocs nav is a list mixing bare paths (``index.md``) with single-key mappings whose
    value is a path or another list. Walk the shape instead of assuming one: a page hidden
    inside a nested section is still a page the site publishes.
    """
    if isinstance(nav, str):
        return {nav}
    if isinstance(nav, dict):
        paths: set[str] = set()
        for value in nav.values():
            paths |= _nav_paths(value)
        return paths
    if isinstance(nav, list):
        paths = set()
        for item in nav:
            paths |= _nav_paths(item)
        return paths
    return set()


def check_docs_site() -> None:
    """Every docs page is reachable from the nav, and the whole site builds.

    MkDocs builds a page that is absent from ``nav`` and logs it at INFO level, so
    ``mkdocs build --strict`` stays green while a reader cannot find the page. This gate
    fails on that page by reading the nav itself, then builds strictly so a nav entry
    pointing at a file that no longer exists is caught in the same run.
    """
    import yaml

    config = yaml.safe_load((ROOT / "mkdocs.yml").read_text(encoding="utf-8")) or {}
    listed = _nav_paths(config.get("nav"))
    docs = sorted((ROOT / "docs").rglob("*.md"))
    missing = [
        str(path.relative_to(ROOT / "docs"))
        for path in docs
        if str(path.relative_to(ROOT / "docs")) not in listed
    ]
    if missing:
        raise Failure(
            "these docs pages are not in mkdocs.yml's nav, so the published site cannot "
            "reach them: " + ", ".join(missing)
        )
    with tempfile.TemporaryDirectory() as destination:
        code, out = _run([sys.executable, "-m", "mkdocs", "build", "--strict", "-d", destination])
    if code != 0:
        raise Failure(f"mkdocs build --strict failed:\n{out}")
