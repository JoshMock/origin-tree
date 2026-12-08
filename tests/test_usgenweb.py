"""The USGenWeb Archives scraper: manifest-driven search, link parsing, weak leads.

Tests run offline. The live results page could not be captured in this
environment, so the HTML below is the shape the manifest's link rule is written
against - a list of transcription links at state-scoped paths, surrounded by
navigation and a link to another site - not a recorded response. Fetching is
monkeypatched; a test that hits the network is a test that fails when the network
does.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from genealogy import usgenweb
from genealogy.ingest import insert
from genealogy.schema import ddl

MANIFEST = (
    Path(__file__).parent.parent / "sources" / "us" / "cemeteries" / "usgenweb-cemeteries.yaml"
)

SEARCH_HTML = """<!DOCTYPE html>
<html><body>
<h1>USGenWeb Archives Search Results</h1>
<p>Matches for the name you searched:</p>
<table>
  <tr><td><a href="http://files.usgwarchives.net/tn/henderson/cemeteries/waugh.txt">
    Waugh Cemetery, Henderson County, Tennessee</a> - transcribed 2003</td></tr>
  <tr><td><a href="http://files.usgwarchives.net/nc/wilkes/cemeteries/waugh-family.txt">
    Waugh family plot, Wilkes County, North Carolina</a></td></tr>
  <tr><td><a href="http://files.usgwarchives.net/tn/henderson/cemeteries/waugh.txt">
    Waugh Cemetery (duplicate link)</a></td></tr>
</table>
<a href="/search/search.htm">Search the Archives again</a>
<a href="https://example.com/elsewhere">A link to another site</a>
</body></html>
"""


@pytest.fixture(scope="module")
def manifest() -> dict:
    return usgenweb.load_manifest(MANIFEST)


def test_manifest_is_a_source_descriptor(manifest):
    """The adapter is driven by the file, so its declared search shape must be present."""
    assert manifest["id"] == "usgenweb_cemeteries"
    assert manifest["acquisition"]["method"] == "scrape"
    assert manifest["licence"]["status"] == "needs-check"
    assert manifest["schema"]["mention_predicate"] == "name_lead"
    assert manifest["search"]["record_kind"] == "transcription_page"
    assert manifest["search"]["results"]["link_host"] == "usgwarchives.net"
    assert manifest["search"]["results"]["link_path_regex"] == "^/[a-z]{2}/"


def test_build_search_url_substitutes_name_and_row_cap(manifest):
    """The URL carries the query and the manifest's row cap, never a placeholder."""
    url = usgenweb.build_search_url(manifest, "William Waugh", 20)
    assert url.startswith("http://www.usgwarchives.net/search/search.cgi/search.htm?")
    assert "q=William+Waugh" in url
    assert "cmd=Search%21" in url
    assert "{" not in url


def test_build_search_url_rejects_an_unfilled_placeholder(manifest):
    """A placeholder the adapter does not substitute must fail before the request."""
    broken = {**manifest, "search": {**manifest["search"], "params": {"q": "{unknown}"}}}
    with pytest.raises(ValueError, match="unsubstituted"):
        usgenweb.build_search_url(broken, "William Waugh")


def test_parse_results_keeps_archive_links_and_drops_navigation(manifest):
    """Only state-scoped links on the archive host are records."""
    hits = usgenweb.parse_results(SEARCH_HTML, manifest["search"])
    urls = [hit["url"] for hit in hits]
    # Document order, with the duplicate link collapsed.
    assert urls == [
        "http://files.usgwarchives.net/tn/henderson/cemeteries/waugh.txt",
        "http://files.usgwarchives.net/nc/wilkes/cemeteries/waugh-family.txt",
    ]
    assert hits[0]["title"] == "Waugh Cemetery, Henderson County, Tennessee"
    assert "transcribed 2003" in (hits[0]["snippet"] or "")


def test_parse_results_requires_the_declared_link_rule(manifest):
    """Without the rule there is nothing to tell a record from navigation, so it raises."""
    no_rules = {key: value for key, value in manifest["search"].items() if key != "results"}
    with pytest.raises(ValueError, match="link_host"):
        usgenweb.parse_results(SEARCH_HTML, no_rules)


def test_normalise_emits_a_name_lead_per_record(manifest):
    """A search hit is a lead, not a citation: the predicate is the weak one."""
    hits = usgenweb.parse_results(SEARCH_HTML, manifest["search"])
    result = usgenweb.normalise({"person_id": "p1"}, manifest, hits)
    assert len(result.records) == 2
    assert {record["record_kind"] for record in result.records} == {"transcription_page"}
    assert [assertion["predicate"] for assertion in result.assertions] == ["name_lead", "name_lead"]
    assert all(
        assertion["source_record_id"] == record["record_url"]
        for assertion, record in zip(result.assertions, result.records, strict=True)
    )


def _seeded_connection(path: str, person_id: str) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(path)
    conn.execute(ddl())
    conn.execute(
        'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
        "VALUES (?, ?, ?, ?, ?)",
        [person_id, "William Waugh", "M", "1775", "1852"],
    )
    conn.execute(
        'INSERT INTO "person_name" (person_id, name, given, surname, source_id) '
        "VALUES (?, ?, ?, ?, ?)",
        [person_id, "William Pitt Waugh", "William Pitt", "Waugh", "gedcom"],
    )
    return conn


def test_ingest_person_searches_each_name_and_writes_leads(tmp_path, monkeypatch):
    """The adapter queries the archive for each name variant and stores the matched pages."""
    person_id = usgenweb._hash("person", "test", "@I1@")
    conn = _seeded_connection(str(tmp_path / "usgenweb.duckdb"), person_id)
    seen: list[str] = []

    def fake_fetch(url: str, manifest: dict, timeout: int | None = None) -> str:
        seen.append(url)
        return SEARCH_HTML

    monkeypatch.setattr(usgenweb, "fetch", fake_fetch)
    monkeypatch.setattr(usgenweb.time, "sleep", lambda seconds: None)
    try:
        result = usgenweb.ingest_person(conn, person_id, MANIFEST)
        assert len(seen) == 2, "the full name and the short form should each be searched"
        assert "q=William+Pitt+Waugh" in seen[0]
        assert "q=William+Waugh" in seen[1]
        assert len(result.records) == 2
        assert all(
            record["record_url"].startswith("http://files.usgwarchives.net/")
            for record in result.records
        )

        insert(conn, result, "usgenweb_cemeteries")
        insert(conn, result, "usgenweb_cemeteries")
        records = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        assertions = conn.execute(
            "SELECT count(*) FROM assertion WHERE predicate = 'name_lead'"
        ).fetchone()[0]
        assert records == 2
        assert assertions == 2
    finally:
        conn.close()


def test_ingest_person_stops_at_the_row_cap_and_reports_it(tmp_path, monkeypatch):
    """The manifest's row cap is a politeness limit: reaching it truncates and is recorded."""
    person_id = usgenweb._hash("person", "test", "@I1@")
    conn = _seeded_connection(str(tmp_path / "usgenweb-cap.duckdb"), person_id)

    def fake_fetch(url: str, manifest: dict, timeout: int | None = None) -> str:
        return SEARCH_HTML

    monkeypatch.setattr(usgenweb, "fetch", fake_fetch)
    monkeypatch.setattr(usgenweb.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(usgenweb, "_default_row_cap", lambda search_block: 1)
    try:
        result = usgenweb.ingest_person(conn, person_id, MANIFEST)
        assert len(result.records) == 1
        assert result.skipped == [{"reason": "row_cap_exceeded", "cap": 1, "hits": 1}]
    finally:
        conn.close()
