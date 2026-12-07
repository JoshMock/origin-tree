#!/usr/bin/env python3
"""Core of the quality-gate suite: shared state, helpers, and the checks tests pin.

Every other gate lives in a sibling module and is registered in ``registry.py``. Run
one gate by name, a group, or the whole suite::

    uv run python -m scripts.checks --list
    uv run python -m scripts.checks manifest-references-exist
    uv run python -m scripts.checks --all

The name of the failing gate is also its mise target (``check:<name>``).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SRC = ROOT / "src" / "genealogy"
TESTS = ROOT / "tests"

#: Modules that legitimately need no test file of their own.
NO_TEST_ALLOWED = {"__init__", "__main__", "cli"}

LICENCE_STATUSES = {"open", "restricted", "needs-check"}

#: Only these modules may write to stdout. Library code returns values; it does not
#: print, so that a caller (the CLI, a report renderer, a test) decides the format.
PRINT_ALLOWED = {"cli.py"}


class Failure(Exception):
    """A quality gate tripped. The message is shown to the agent verbatim."""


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


def check_new_manifests_declare_a_machine_interface() -> None:
    """A manifest the branch adds that declares ``method: api`` declares a queryable URL.

    ``acquisition.method`` says how this project reaches a source, and a URL's ``type`` says
    what answers. An ``api`` or ``query_endpoint`` entry promises a program structured
    records, while a ``landing_page`` is a page for a person. A manifest declaring
    ``method: api`` beside only a landing page contradicts itself: the GLO records host was
    catalogued that way, the probe saw HTTP 200, the badge was true, and the capability
    beside it was false.

    Only manifests the branch adds are held to the rule. A handful of settled entries carry
    the same mislabel, and correcting one means verifying that provider's real interface,
    which is a separate, reviewed change. The fix for a new manifest is to declare the
    endpoint a program actually queries, or to declare the method a person really uses.
    """
    import yaml

    from genealogy.manifest import QUERY_TYPES, urls_of

    for path in _manifests_added_since_main():
        rel = path.relative_to(ROOT)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise Failure(f"{rel}: not valid YAML - {exc}") from exc
        acquisition = data.get("acquisition") or {}
        if str(acquisition.get("method") or "") != "api":
            continue
        try:
            entries = urls_of(data)
        except ValueError as exc:
            raise Failure(f"{rel}: {exc}") from exc
        if any(entry["type"] in QUERY_TYPES for entry in entries):
            continue
        declared = ", ".join(sorted({entry["type"] for entry in entries})) or "none"
        raise Failure(
            f"{rel}: acquisition.method is api but the manifest declares no queryable URL "
            f"(it declares: {declared}). An api source promises a program structured "
            "records; a landing_page promises a person a page. Declare the endpoint with "
            "type api or query_endpoint, or declare the method a person really uses (manual)."
        )


#: A manifest path a module or docstring names, e.g. ``sources/wikidata.yaml``. The
#: backticked form in a docstring counts: an adapter's docstring saying "driven by X" is a
#: claim about the repo, and a renamed manifest leaves it pointing at nothing.
MANIFEST_REFERENCE_RE = re.compile(r"""["'`]((?:sources|joins)/[^"'`*<>]+\.yaml)["'`]""")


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


def _run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return proc.returncode, (proc.stdout + proc.stderr).strip()
