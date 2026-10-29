"""The GND adapter: manifest-driven search, normalise to canonical rows.

Tests run offline. The payloads below are trimmed lobid-gnd search
responses shaped like the real one (verified against ``?q=Waugh`` on
2026-10-28): ``member`` entries carry ``gndIdentifier``,
``preferredName``, ``dateOfBirth`` (array), ``dateOfDeath`` (array).
Fetching is exercised separately by hand: a test that hits the network
is a test that fails when the network does.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from genealogy.gnd import (
    _candidate,
    _first_date,
    build_search_url,
    ingest_person,
    load_manifest,
    normalise,
)
from genealogy.ingest import insert
from genealogy.query import person_report
from genealogy.schema import ddl

MANIFEST = Path(__file__).parent.parent / "sources" / "de" / "identifiers" / "gnd.yaml"
FIXTURES = Path(__file__).parent / "fixtures" / "gnd"


@pytest.fixture(scope="module")
def manifest():
    return load_manifest(MANIFEST)


def test_manifest_is_a_source_descriptor(manifest):
    """The adapter is driven by the file, so its required fields must be present."""
    assert manifest["id"] == "gnd"
    assert manifest["licence"]["status"] == "open"
    assert manifest["licence"]["id"] == "CC0-1.0"
    assert manifest["acquisition"]["method"] == "api"
    assert manifest["acquisition"]["urls"] == [
        {"url": "https://lobid.org/gnd/search", "type": "api"}
    ]
    assert manifest["schema"]["identifier_scheme"] == "gnd"
    assert manifest["provenance"]["required"] is True


def test_build_search_url_uses_manifest_endpoint(manifest):
    """The URL must come from the manifest, not from code."""
    url = build_search_url(manifest, "Waugh", size=3)
    assert url.startswith("https://lobid.org/gnd/search?")
    assert "q=Waugh" in url
    assert "format=json" in url
    assert "size=3" in url
    assert "filter=type%3APerson" in url or "filter=type:Person" in url


def test_first_date_handles_arrays_and_strings():
    """``dateOfBirth``/``dateOfDeath`` are arrays in the lobid payload."""
    assert _first_date(["1899"]) == "1899"
    assert _first_date(["1899", "1900"]) == "1899"
    assert _first_date("1899") == "1899"
    assert _first_date([]) is None
    assert _first_date(None) is None
    assert _first_date([""]) is None


def test_candidate_extracts_fields(manifest):
    member = {
        "gndIdentifier": "118632523",
        "preferredName": "Waugh, Evelyn",
        "dateOfBirth": ["1903"],
        "dateOfDeath": ["1966"],
    }
    c = _candidate(member, manifest)
    assert c["gnd_id"] == "118632523"
    assert c["preferred_name"] == "Waugh, Evelyn"
    assert c["date_of_birth"] == "1903"
    assert c["date_of_death"] == "1966"
    assert c["record_url"] == "https://d-nb.info/gnd/118632523"


def test_candidate_handles_missing_fields(manifest):
    """A malformed record must not crash the adapter."""
    assert _candidate({}, manifest)["gnd_id"] is None
    assert _candidate({"gndIdentifier": "123"}, manifest)["preferred_name"] is None
    assert (
        _candidate({"gndIdentifier": "123", "preferredName": ""}, manifest)["preferred_name"]
        is None
    )


def test_normalise_single_clean_candidate(manifest):
    """One clean member -> one identifier, one name, birth + death assertions."""
    payload = {
        "totalItems": 1,
        "member": [
            {
                "gndIdentifier": "118632523",
                "preferredName": "Waugh, Evelyn",
                "dateOfBirth": ["1903"],
                "dateOfDeath": ["1966"],
            }
        ],
    }
    result = normalise(payload, manifest, person_id="p1")
    assert len(result.identifiers) == 1
    assert result.identifiers[0]["scheme"] == "gnd"
    assert result.identifiers[0]["value"] == "118632523"
    assert len(result.names) == 1
    assert result.names[0]["name"] == "Waugh, Evelyn"
    predicates = {a["predicate"] for a in result.assertions}
    assert {"has_name", "has_gnd_id", "birth_date", "death_date"} <= predicates
    birth = next(a for a in result.assertions if a["predicate"] == "birth_date")
    assert birth["object_id"] == "1903"
    assert birth["source_record_id"] == "https://d-nb.info/gnd/118632523"
    assert birth["method"] == "gnd_authority_lookup"


def test_normalise_several_candidates_keeps_stable_order(manifest):
    """Several members -> several identifiers, in the order the API returned them."""
    payload = {
        "totalItems": 3,
        "member": [
            {
                "gndIdentifier": "118632523",
                "preferredName": "Waugh, Evelyn",
                "dateOfBirth": ["1903"],
                "dateOfDeath": ["1966"],
            },
            {
                "gndIdentifier": "1217289631",
                "preferredName": "Waugh, Patricia",
                "dateOfBirth": ["1956"],
            },
            {
                "gndIdentifier": "123456789",
                "preferredName": "Waugh, Alexander",
                "dateOfBirth": ["1970"],
                "dateOfDeath": ["2020"],
            },
        ],
    }
    result = normalise(payload, manifest, person_id="p1")
    assert [i["value"] for i in result.identifiers] == [
        "118632523",
        "1217289631",
        "123456789",
    ]
    assert len(result.names) == 3
    # Truncation is reported: totalItems (3) equals returned (3), so no truncation entry.
    truncation = [s for s in result.skipped if s.get("reason") == "truncated_page"]
    assert truncation == []


def test_normalise_no_candidates(manifest):
    """An empty member list -> no rows, no crash."""
    payload = {"totalItems": 0, "member": []}
    result = normalise(payload, manifest, person_id="p1")
    assert result.identifiers == []
    assert result.names == []
    assert result.assertions == []
    assert result.skipped == []


def test_normalise_member_missing_dates(manifest):
    """A member without dates still produces an identifier + name, but no date assertions."""
    payload = {
        "totalItems": 1,
        "member": [
            {
                "gndIdentifier": "123456789",
                "preferredName": "Waugh, Anonymous",
            }
        ],
    }
    result = normalise(payload, manifest, person_id="p1")
    assert len(result.identifiers) == 1
    assert len(result.names) == 1
    predicates = {a["predicate"] for a in result.assertions}
    assert {"has_name", "has_gnd_id"} <= predicates
    assert "birth_date" not in predicates
    assert "death_date" not in predicates


def test_normalise_truncated_page_is_reported(manifest):
    """When totalItems > len(member), the result records the truncation."""
    payload = {
        "totalItems": 126,
        "member": [
            {
                "gndIdentifier": "118632523",
                "preferredName": "Waugh, Evelyn",
                "dateOfBirth": ["1903"],
            }
        ],
    }
    result = normalise(payload, manifest, person_id="p1")
    truncation = [s for s in result.skipped if s.get("reason") == "truncated_page"]
    assert len(truncation) == 1
    assert truncation[0]["total_items"] == 126
    assert truncation[0]["returned"] == 1


def test_normalise_skips_members_without_gnd_id(manifest):
    """A member without a GND id is skipped, not inserted."""
    payload = {
        "totalItems": 1,
        "member": [
            {"preferredName": "Nameless Wonder", "dateOfBirth": ["1900"]},
            {
                "gndIdentifier": "118632523",
                "preferredName": "Waugh, Evelyn",
                "dateOfBirth": ["1903"],
            },
        ],
    }
    result = normalise(payload, manifest, person_id="p1")
    assert len(result.identifiers) == 1
    assert result.identifiers[0]["value"] == "118632523"
    assert any("no gndIdentifier" in s.get("reason", "") for s in result.skipped)


def test_normalise_live_waugh_fixture(manifest):
    """The real response shape from lobid-gnd must normalise without crashing."""
    payload = json.loads((FIXTURES / "waugh_search.json").read_text(encoding="utf-8"))
    result = normalise(payload, manifest, person_id="p1")
    # The live query returned 3 members; all three should become identifiers.
    assert len(result.identifiers) == 3
    # totalItems was 126, so truncation is reported.
    truncation = [s for s in result.skipped if s.get("reason") == "truncated_page"]
    assert len(truncation) == 1
    assert truncation[0]["total_items"] == 126


def test_normalised_rows_insert_and_report(manifest, tmp_path):
    """The adapter's output must survive the same insert path GEDCOM ingestion uses."""
    path = tmp_path / "gnd.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        # Seed a person row so the identifier has something to attach to.
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            ["p1", "Evelyn Waugh", "M", "1903", "1966"],
        )
        payload = {
            "totalItems": 1,
            "member": [
                {
                    "gndIdentifier": "118632523",
                    "preferredName": "Waugh, Evelyn",
                    "dateOfBirth": ["1903"],
                    "dateOfDeath": ["1966"],
                }
            ],
        }
        result = normalise(payload, manifest, person_id="p1")
        insert(conn, result, "gnd")
        # The identifier is stored.
        row = conn.execute(
            "SELECT scheme, value, source_id FROM person_identifier WHERE person_id = ?",
            ["p1"],
        ).fetchone()
        assert row == ("gnd", "118632523", "gnd")
        # The report shows the GND-sourced assertions.
        report = person_report(conn, "p1")
        assert report is not None
        assert "Waugh, Evelyn" in report
        assert "1903" in report
        assert "1966" in report
        assert "d-nb.info/gnd/118632523" in report
        assert "source gnd" in report
    finally:
        conn.close()


def test_rerun_is_a_noop(manifest, tmp_path):
    """Re-running the adapter inserts nothing new: the content hash makes it idempotent."""
    path = tmp_path / "gnd_noop.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            ["p1", "Evelyn Waugh", "M", "1903", "1966"],
        )
        payload = {
            "totalItems": 1,
            "member": [
                {
                    "gndIdentifier": "118632523",
                    "preferredName": "Waugh, Evelyn",
                    "dateOfBirth": ["1903"],
                    "dateOfDeath": ["1966"],
                }
            ],
        }
        result1 = normalise(payload, manifest, person_id="p1")
        insert(conn, result1, "gnd")
        count_before = conn.execute("SELECT count(*) FROM assertion").fetchone()[0]
        id_before = conn.execute("SELECT count(*) FROM person_identifier").fetchone()[0]
        # Re-run.
        result2 = normalise(payload, manifest, person_id="p1")
        insert(conn, result2, "gnd")
        count_after = conn.execute("SELECT count(*) FROM assertion").fetchone()[0]
        id_after = conn.execute("SELECT count(*) FROM person_identifier").fetchone()[0]
        assert count_after == count_before
        assert id_after == id_before
    finally:
        conn.close()


def test_ingest_person_reads_the_manifest(monkeypatch, tmp_path):
    """ingest_person must take its endpoint from the manifest, not from code."""
    path = tmp_path / "gnd_ingest.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            ["p1", "Evelyn Waugh", "M", "1903", "1966"],
        )

        calls = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return b'{"totalItems": 0, "member": []}'

        def fake_urlopen(request, timeout=None):
            calls["url"] = request.full_url
            return FakeResponse()

        monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
        monkeypatch.setattr("genealogy.gnd.time.sleep", lambda _s: None)
        ingest_person(conn, "p1", MANIFEST)
        assert "lobid.org/gnd/search" in calls["url"]
        assert "q=Evelyn+Waugh" in calls["url"] or "q=Evelyn%20Waugh" in calls["url"]
        assert "format=json" in calls["url"]
    finally:
        conn.close()
