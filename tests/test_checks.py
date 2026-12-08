"""Tests for the quality gates that review this repo, starting with the manifest-reference one.

A quality gate is a claim that the repo is sound, so a quality gate that silently stops checking
is worse than no quality gate: it passes and the reader believes it. These tests exist because
that exact thing nearly shipped - a skip added to silence a false failure was written wide
enough to swallow a real broken reference too.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import checks  # noqa: E402
import checks.docs  # noqa: E402  (loaded for the docs-site gate tests below)
import checks.manifests  # noqa: E402  (the manifest gates themselves are exercised below)


@pytest.fixture
def fake_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point the quality gate at a scratch repo containing one module and one manifest."""

    def build(module_text: str, *, manifests: tuple[str, ...] = ()) -> None:
        src = tmp_path / "src" / "genealogy"
        src.mkdir(parents=True, exist_ok=True)
        module = src / "adapter.py"
        module.write_text(module_text, encoding="utf-8")
        for relative in manifests:
            target = tmp_path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("id: something\n", encoding="utf-8")
        monkeypatch.setattr(checks, "ROOT", tmp_path)
        monkeypatch.setattr(checks, "_source_files", lambda: [module])

    return build


def test_a_manifest_a_module_names_and_that_exists_passes(fake_module) -> None:
    fake_module(
        'MANIFEST = Path("sources/us/land/roll-book.yaml")\n',
        manifests=("sources/us/land/roll-book.yaml",),
    )
    checks.check_manifest_references_exist()


def test_a_missing_manifest_is_reported_with_the_module_and_line(fake_module) -> None:
    fake_module('MANIFEST = Path("sources/us/land/gone.yaml")\n')
    with pytest.raises(checks.Failure) as excinfo:
        checks.check_manifest_references_exist()
    assert "adapter.py:1 names sources/us/land/gone.yaml" in str(excinfo.value)


def test_a_raw_string_regex_is_a_pattern_not_a_claim(fake_module) -> None:
    """The case the skip exists for: code that scans for manifest paths is not naming one."""
    fake_module('REFERENCE = re.compile(r"sources/[\\w./-]+\\.yaml")\n')
    checks.check_manifest_references_exist()


def test_a_non_raw_regex_with_escapes_is_also_a_pattern(fake_module) -> None:
    fake_module('REFERENCE = re.compile("sources/[\\\\w./-]+\\\\.yaml")\n')
    checks.check_manifest_references_exist()


def test_a_missing_path_holding_regex_punctuation_is_still_reported(fake_module) -> None:
    """A real path may contain punctuation that a regex also uses; it is still a path.

    This is the reference an earlier, wider skip let through: it rejected any match holding
    any single metacharacter, so a module naming a deleted ``roll(1).yaml`` looked clean.
    """
    fake_module('MANIFEST = Path("sources/us/land/roll(1).yaml")\n')
    with pytest.raises(checks.Failure) as excinfo:
        checks.check_manifest_references_exist()
    assert "roll(1).yaml" in str(excinfo.value)


def test_the_signals_are_a_raw_prefix_or_a_backslash(fake_module) -> None:
    raw = 'x = re.compile(  r"sources/us/land/roll.yaml" )'
    assert checks._is_pattern_not_path(raw, checks.MANIFEST_REFERENCE_RE.search(raw)) is True

    escaped = 'x = re.compile("sources/[\\\\w./-]+\\\\.yaml")'
    assert (
        checks._is_pattern_not_path(escaped, checks.MANIFEST_REFERENCE_RE.search(escaped)) is True
    )

    plain = 'MANIFEST = Path("sources/us/land/roll.yaml")'
    assert checks._is_pattern_not_path(plain, checks.MANIFEST_REFERENCE_RE.search(plain)) is False


def test_this_repo_passes_the_quality_gate_it_ships() -> None:
    """Integration, unpatched: the real module set, including the new manifest-path scanner."""
    checks.check_manifest_references_exist()


@pytest.fixture
def fake_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point the manifest quality gates at a scratch sources/ directory."""

    def build(*manifests: tuple[str, str]) -> list[Path]:
        written = []
        for relative, text in manifests:
            target = tmp_path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            written.append(target)
        monkeypatch.setattr(checks, "ROOT", tmp_path)
        return written

    return build


def test_an_id_matching_its_filename_passes(fake_sources) -> None:
    fake_sources(("sources/us/land/roll-book.yaml", "id: roll_book\n"))
    checks.check_manifest_ids_match_filenames()


def test_an_id_that_does_not_match_its_filename_is_reported(fake_sources) -> None:
    fake_sources(("sources/us/land/roll-book.yaml", "id: land_roll\n"))
    with pytest.raises(checks.Failure) as excinfo:
        checks.check_manifest_ids_match_filenames()
    assert "land_roll" in str(excinfo.value)
    assert "roll_book" in str(excinfo.value)
    assert "hyphens replaced by underscores" in str(excinfo.value)


def test_a_new_needs_check_manifest_with_a_quoted_licence_passes(fake_sources, monkeypatch) -> None:
    paths = fake_sources(
        (
            "sources/us/land/new.yaml",
            "id: new\nlicence:\n  status: needs-check\n  note: '\"Records may be copied for research.\"'\n",
        )
    )
    monkeypatch.setattr(checks, "_manifests_added_since_main", lambda: paths)
    checks.check_new_licences_cite_evidence()


def test_a_new_needs_check_manifest_stating_no_licence_passes(fake_sources, monkeypatch) -> None:
    paths = fake_sources(
        (
            "sources/us/land/new.yaml",
            "id: new\nlicence:\n  status: needs-check\n  note: No explicit licence is published.\n",
        )
    )
    monkeypatch.setattr(checks, "_manifests_added_since_main", lambda: paths)
    checks.check_new_licences_cite_evidence()


def test_a_new_needs_check_manifest_with_a_bare_paraphrase_fails(fake_sources, monkeypatch) -> None:
    paths = fake_sources(
        (
            "sources/us/land/new.yaml",
            "id: new\nlicence:\n  status: needs-check\n  note: Research use appears to be allowed.\n",
        )
    )
    monkeypatch.setattr(checks, "_manifests_added_since_main", lambda: paths)
    with pytest.raises(checks.Failure) as excinfo:
        checks.check_new_licences_cite_evidence()
    assert "neither quotes the licence nor says it is absent" in str(excinfo.value)


def test_an_existing_manifest_is_not_held_to_the_evidence_rule(fake_sources, monkeypatch) -> None:
    """Only manifests this branch adds are checked; the settled catalog is not rewritten."""
    fake_sources(
        (
            "sources/us/land/old.yaml",
            "id: old\nlicence:\n  status: needs-check\n  note: Research use appears to be allowed.\n",
        )
    )
    monkeypatch.setattr(checks, "_manifests_added_since_main", lambda: [])
    checks.check_new_licences_cite_evidence()


def test_a_new_scrape_manifest_quoting_a_scraping_ban_fails(fake_sources, monkeypatch) -> None:
    """The case the rule exists for: a scrape method beside terms that refuse it."""
    paths = fake_sources(
        (
            "sources/us/land/new.yaml",
            """id: new
acquisition:
  method: scrape
licence:
  status: needs-check
  note: "No unauthorized mass downloading or scraping into any format is permitted."
""",
        )
    )
    monkeypatch.setattr(checks, "_manifests_added_since_main", lambda: paths)
    with pytest.raises(checks.Failure) as excinfo:
        checks.check_new_manifests_match_declared_method()
    assert "forbid harvesting" in str(excinfo.value)


def test_a_new_scrape_manifest_quoting_permission_passes(fake_sources, monkeypatch) -> None:
    """The false finding the rule must not make: "do not prohibit" is a grant, not a ban."""
    paths = fake_sources(
        (
            "sources/us/land/new.yaml",
            """id: new
acquisition:
  method: scrape
licence:
  status: needs-check
  note: "The terms do not prohibit crawling; a two-second delay is asked for."
""",
        )
    )
    monkeypatch.setattr(checks, "_manifests_added_since_main", lambda: paths)
    checks.check_new_manifests_match_declared_method()


def test_a_new_manual_manifest_quoting_a_scraping_ban_passes(fake_sources, monkeypatch) -> None:
    paths = fake_sources(
        (
            "sources/us/land/new.yaml",
            """id: new
acquisition:
  method: manual
licence:
  status: needs-check
  note: "No unauthorized mass downloading or scraping into any format is permitted."
""",
        )
    )
    monkeypatch.setattr(checks, "_manifests_added_since_main", lambda: paths)
    checks.check_new_manifests_match_declared_method()


def test_an_existing_scrape_manifest_is_not_held_to_the_method_rule(
    fake_sources, monkeypatch
) -> None:
    """Only manifests this branch adds are checked; the settled catalog is not rewritten."""
    fake_sources(
        (
            "sources/us/land/old.yaml",
            """id: old
acquisition:
  method: scrape
licence:
  status: needs-check
  note: "No unauthorized scraping."
""",
        )
    )
    monkeypatch.setattr(checks, "_manifests_added_since_main", lambda: [])
    checks.check_new_manifests_match_declared_method()


def test_an_api_manifest_with_only_a_landing_page_fails(fake_sources) -> None:
    """The case the rule exists for: method api beside a page written for a person."""
    fake_sources(
        (
            "sources/us/land/new.yaml",
            """id: new
acquisition:
  method: api
  urls:
    - url: https://example.test/
      type: landing_page
""",
        )
    )
    with pytest.raises(checks.Failure) as excinfo:
        checks.check_manifests_declare_a_machine_interface()
    assert "declares no machine interface" in str(excinfo.value)


def test_an_api_manifest_with_no_urls_fails(fake_sources) -> None:
    """An api method with nothing declared to query contradicts itself."""
    fake_sources(
        (
            "sources/us/land/new.yaml",
            """id: new
acquisition:
  method: api
  urls: []
  note: the records are not reachable at a URL
""",
        )
    )
    with pytest.raises(checks.Failure) as excinfo:
        checks.check_manifests_declare_a_machine_interface()
    assert "declares are: none" in str(excinfo.value)


def test_an_api_manifest_with_an_api_url_passes(fake_sources) -> None:
    fake_sources(
        (
            "sources/us/land/new.yaml",
            """id: new
acquisition:
  method: api
  urls:
    - url: https://example.test/api
      type: api
""",
        )
    )
    checks.check_manifests_declare_a_machine_interface()


def test_an_api_manifest_with_a_query_endpoint_passes(fake_sources) -> None:
    fake_sources(
        (
            "sources/us/land/new.yaml",
            """id: new
acquisition:
  method: api
  urls:
    - url: https://example.test/search
      type: query_endpoint
    - url: https://example.test/
      type: landing_page
""",
        )
    )
    checks.check_manifests_declare_a_machine_interface()


def test_an_api_manifest_served_by_the_search_engine_passes(fake_sources) -> None:
    """A search: block is the generic engine's queryable endpoint; the landing page is a person's."""
    fake_sources(
        (
            "sources/us/land/new.yaml",
            """id: new
acquisition:
  method: api
  urls:
    - url: https://example.test/
      type: landing_page
search:
  url: https://example.test/search
""",
        )
    )
    checks.check_manifests_declare_a_machine_interface()


def test_a_manual_manifest_with_only_a_landing_page_passes(fake_sources) -> None:
    """A person reads the page; that is what manual means, and the rule does not apply."""
    fake_sources(
        (
            "sources/us/land/new.yaml",
            """id: new
acquisition:
  method: manual
  urls:
    - url: https://example.test/
      type: landing_page
""",
        )
    )
    checks.check_manifests_declare_a_machine_interface()


def test_a_settled_manifest_is_also_checked(fake_sources) -> None:
    """The rule holds every manifest, not only the ones a branch adds.

    The review of the new-manifest version asked for this: a false ``api`` is a false claim
    wherever it sits, and exempting the settled catalog is how the mislabel persisted.
    """
    fake_sources(
        (
            "sources/us/land/old.yaml",
            """id: old
acquisition:
  method: api
  urls:
    - url: https://example.test/
      type: landing_page
""",
        )
    )
    with pytest.raises(checks.Failure):
        checks.check_manifests_declare_a_machine_interface()


def test_a_bad_url_type_is_reported_with_its_location(fake_sources) -> None:
    """A model shape error names the field it came from, so the failure is actionable."""
    fake_sources(
        (
            "sources/us/land/new.yaml",
            """id: new
acquisition:
  method: api
  urls:
    - url: https://example.test/api
      type: api2
""",
        )
    )
    with pytest.raises(checks.Failure) as excinfo:
        checks.check_manifests_declare_a_machine_interface()
    assert "acquisition.urls.0.type" in str(excinfo.value)


def test_this_repo_passes_the_machine_interface_gate_it_ships() -> None:
    """Integration, unpatched: every real manifest declares what its method claims."""
    checks.check_manifests_declare_a_machine_interface()


def test_an_unanswerable_git_diff_fails_open(monkeypatch) -> None:
    """A checkout without origin/main cannot tell new from settled, so the rule does not fire."""

    def explode(*args, **kwargs):
        raise checks.subprocess.CalledProcessError(128, "git")

    monkeypatch.setattr(checks.subprocess, "run", explode)
    assert checks._manifests_added_since_main() == []


def test_docs_nav_paths_walk_nested_sections() -> None:
    """A page inside a nested section is still a page the site publishes."""
    nav = [
        "index.md",
        {"Tutorials": ["tutorials/a.md", {"Deep": "tutorials/b.md"}]},
    ]
    assert checks.docs._nav_paths(nav) == {"index.md", "tutorials/a.md", "tutorials/b.md"}


def test_this_repo_passes_the_docs_site_gate_it_ships() -> None:
    """Integration, unpatched: the real nav names every docs page and the site builds."""
    checks.docs.check_docs_site()


@pytest.mark.parametrize(
    "gate",
    [
        checks.manifests.check_search_blocks_declare_contract,
        checks.manifests.check_manifests_well_formed,
        checks.manifests.check_manifests_declare_licence,
        checks.manifests.check_mention_predicates_render,
    ],
    ids=lambda gate: gate.__name__,
)
def test_this_repo_passes_the_manifest_gates_it_ships(gate) -> None:
    """Integration, unpatched: the refactored gates fire over the real catalog.

    A model test cannot catch the wiring; a gate pointed at the wrong model, or at none, still
    passes. Each gate runs here against sources/.
    """
    gate()
