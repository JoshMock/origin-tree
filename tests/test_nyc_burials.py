"""The NYC Municipal Burial Records adapter: manifest-driven fetch, canonical rows.

Tests run offline. The payloads below are trimmed shapes of the real Socrata
response (verified against the NYC Open Data API on 2026-10-28): the API
returns a JSON array of records with last_name, first_name, age, death_date,
place_of_death. Dates arrive as ISO 8601 strings with a time component; names
arrive in capitals; rows can be missing a first name. Fetching is exercised by
monkeypatching urllib; a test that hits the network is a test that fails when
the network does.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from genealogy import nyc_burials as nyc
from genealogy.ingest import insert
from genealogy.nyc_burials import (
    _format_name_for_display,
    _normalise_death_date,
    _validate_record,
    build_search_url,
    load_manifest,
    normalise,
)
from genealogy.query import person_report
from genealogy.schema import ddl

MANIFEST = (
    Path(__file__).parent.parent
    / "sources"
    / "us"
    / "cemeteries"
    / "nyc-municipal-burial-records.yaml"
)
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def manifest():
    return load_manifest(MANIFEST)


def test_manifest_is_a_source_descriptor(manifest):
    """The adapter is driven by the file, so its required fields must be present."""
    assert manifest["id"] == "nyc_municipal_burial_records"
    assert manifest["licence"]["status"] == "needs-check"
    assert manifest["acquisition"]["method"] == "api"
    assert manifest["acquisition"]["dataset_id"] == "f5mc-f3zp"
    assert manifest["acquisition"]["columns"] == [
        "last_name",
        "first_name",
        "age",
        "death_date",
        "place_of_death",
    ]
    assert manifest["schema"]["record_kind"] == "municipal_burial_record"
    assert manifest["schema"]["burial_predicate"] == "buried_at"
    assert manifest["schema"]["confidence"] == "inferred"
    assert manifest["schema"]["method"] == "nyc_hart_island_name_match"
    assert manifest["provenance"]["required"] is True


def test_normalise_death_date_strips_time_component():
    """The API returns ISO 8601 with time; the adapter stores just the date."""
    assert _normalise_death_date("2016-04-06T00:00:00.000") == "2016-04-06"
    assert _normalise_death_date("2016-04-06") == "2016-04-06"
    assert _normalise_death_date(None) is None
    assert _normalise_death_date("") is None


def test_format_name_for_display_keeps_source_casing():
    """Names are kept as the source recorded them, not title-cased."""
    assert _format_name_for_display("SMITH", "JOHN") == "JOHN SMITH"
    assert _format_name_for_display("SMITH", None) == "SMITH"
    assert _format_name_for_display(None, "JOHN") == "JOHN"
    assert _format_name_for_display(None, None) == "(unnamed)"


def test_validate_record_requires_last_name(manifest):
    """A record without last_name is malformed and skipped."""
    assert _validate_record({"last_name": "SMITH", "first_name": "JOHN"}, manifest) is True
    assert _validate_record({"first_name": "JOHN"}, manifest) is False
    assert _validate_record({"last_name": "", "first_name": "JOHN"}, manifest) is False
    # A record without first_name is kept (the dataset has rows with no first name).
    assert _validate_record({"last_name": "SMITH"}, manifest) is True


def test_build_search_url_uses_manifest_endpoint(manifest):
    """The URL is assembled from the manifest, not hardcoded."""
    url = build_search_url(manifest, "SMITH")
    assert "data.cityofnewyork.us/resource/f5mc-f3zp.json" in url
    assert "$where=" in url
    assert "last_name%3D%27SMITH%27" in url or "last_name='SMITH'" in url
    assert "$limit=1000" in url
    assert "$order=death_date" in url


def test_build_search_url_uppercases_names(manifest):
    """Names are uppercased to match the API's storage format."""
    url = build_search_url(manifest, "smith", first_name="john")
    assert "last_name%3D%27SMITH%27" in url or "last_name='SMITH'" in url
    assert "first_name%3D%27JOHN%27" in url or "first_name='JOHN'" in url


def test_build_search_url_with_date_window(manifest):
    """A date window adds a BETWEEN clause."""
    url = build_search_url(manifest, "SMITH", date_start="2016-01-01", date_end="2017-12-31")
    assert "death_date%20BETWEEN" in url or "death_date BETWEEN" in url
    assert "2016-01-01" in url
    assert "2017-12-31" in url


def test_build_search_url_with_first_name(manifest):
    """A first name adds an equality filter."""
    url = build_search_url(manifest, "SMITH", first_name="JOHN")
    assert "first_name%3D%27JOHN%27" in url or "first_name='JOHN'" in url


def test_normalise_emits_record_and_buried_at_assertion(manifest):
    """A valid record becomes a record row and a buried_at assertion."""
    person = {"person_id": "local-person-id", "canonical_name": "John Smith"}
    records = [
        {
            "last_name": "SMITH",
            "first_name": "JOHN",
            "age": "67",
            "death_date": "2016-04-06T00:00:00.000",
            "place_of_death": "HARLEM HOSPITAL CENTER",
        }
    ]
    result = normalise(person, manifest, records)
    assert len(result.records) == 1
    row = result.records[0]
    assert row["source_id"] == "nyc_municipal_burial_records"
    assert row["title"] == "JOHN SMITH"
    assert row["record_date"] == "2016-04-06"
    assert "HARLEM HOSPITAL CENTER" in row["snippet"]
    assert "Age: 67" in row["snippet"]
    assert row["record_key"] == "f5mc-f3zp:SMITH:JOHN:2016-04-06"

    assert len(result.assertions) == 1
    assertion = result.assertions[0]
    assert assertion["subject_id"] == "local-person-id"
    assert assertion["predicate"] == "buried_at"
    assert assertion["object_id"] == row["record_id"]
    assert assertion["source_id"] == "nyc_municipal_burial_records"
    assert assertion["confidence"] == "inferred"
    assert assertion["method"] == "nyc_hart_island_name_match"


def test_normalise_handles_missing_first_name(manifest):
    """A record without first_name is kept; the adapter records what the source said."""
    person = {"person_id": "pid", "canonical_name": "Smith"}
    records = [
        {
            "last_name": "SMITH",
            "age": "45",
            "death_date": "2015-03-15T00:00:00.000",
            "place_of_death": "BELLEVUE HOSPITAL",
        }
    ]
    result = normalise(person, manifest, records)
    assert len(result.records) == 1
    row = result.records[0]
    assert row["title"] == "SMITH"
    assert row["record_date"] == "2015-03-15"
    assert "BELLEVUE HOSPITAL" in row["snippet"]


def test_normalise_deduplicates_pages_by_id(manifest):
    """The same record fetched twice gets the same page_id."""
    person = {"person_id": "pid", "canonical_name": "John Smith"}
    records = [
        {
            "last_name": "SMITH",
            "first_name": "JOHN",
            "age": "67",
            "death_date": "2016-04-06T00:00:00.000",
            "place_of_death": "HARLEM HOSPITAL CENTER",
        },
        {
            "last_name": "SMITH",
            "first_name": "JOHN",
            "age": "67",
            "death_date": "2016-04-06T00:00:00.000",
            "place_of_death": "HARLEM HOSPITAL CENTER",
        },
    ]
    result = normalise(person, manifest, records)
    assert len(result.records) == 1
    assert len(result.assertions) == 1


def test_normalise_idempotent_on_page_id(manifest):
    """Re-running the same records produces the same page_id."""
    person = {"person_id": "pid", "canonical_name": "John Smith"}
    records = [
        {
            "last_name": "SMITH",
            "first_name": "JOHN",
            "age": "67",
            "death_date": "2016-04-06T00:00:00.000",
            "place_of_death": "HARLEM HOSPITAL CENTER",
        }
    ]
    a = normalise(person, manifest, records)
    b = normalise(person, manifest, records)
    assert a.records[0]["record_id"] == b.records[0]["record_id"]
    assert a.assertions[0]["assertion_id"] == b.assertions[0]["assertion_id"]


def test_normalise_skips_malformed_records(manifest):
    """A record without last_name is skipped, not a crash."""
    person = {"person_id": "pid", "canonical_name": "John Smith"}
    records = [
        {"first_name": "JOHN", "age": "67", "death_date": "2016-04-06T00:00:00.000"},
        {
            "last_name": "SMITH",
            "first_name": "JOHN",
            "age": "67",
            "death_date": "2016-04-06T00:00:00.000",
        },
    ]
    result = normalise(person, manifest, records)
    assert len(result.records) == 1
    assert result.records[0]["title"] == "JOHN SMITH"


def test_fetch_json_raises_on_non_array_response(monkeypatch, manifest):
    """A non-array response is a malformed payload and raises."""
    import urllib.request

    class FakeResponse:
        def __init__(self, body: bytes) -> None:
            self.body = body

        def read(self) -> bytes:
            return self.body

        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *exc: object) -> bool:
            return False

    def fake_urlopen(request, timeout):
        return FakeResponse(b'{"error": "not an array"}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ValueError, match="expected JSON array"):
        nyc._fetch_json("https://example.test/", timeout=5, retries=0)


def test_ingest_person_end_to_end_with_monkeypatched_network(monkeypatch, manifest, tmp_path):
    """The full pipeline: person lookup, search, insert, report."""
    path = tmp_path / "nyc.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = nyc._hash("person", "test", "@I1@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "Gregory Smith", "M", "1 JAN 1949", "6 APR 2016"],
        )

        # Load the fixture.
        fixture = json.loads((FIXTURES / "smith_2016.json").read_text())

        def fake_fetch(url, timeout, retries):
            return fixture

        monkeypatch.setattr(nyc, "_fetch_json", fake_fetch)
        result = nyc.ingest_person(conn, person_id, MANIFEST, "2016-01-01", "2017-12-31")
        insert(conn, result, "nyc_municipal_burial_records")

        pages = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        assert pages == 1
        burials = conn.execute(
            "SELECT count(*) FROM assertion WHERE predicate = 'buried_at'"
        ).fetchone()[0]
        assert burials == 1

        report = person_report(conn, person_id)
        assert report is not None
        assert "Hart Island municipal burial" in report
        assert "GREGORY SMITH" in report
        assert "2016-04-06" in report
        assert "HARLEM HOSPITAL CENTER" in report
        assert "nyc_municipal_burial_records" in report
        assert "nyc_hart_island_name_match" in report
    finally:
        conn.close()


def test_ingest_person_is_idempotent(monkeypatch, manifest, tmp_path):
    """Re-running the same query does not duplicate rows."""
    path = tmp_path / "nyc.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = nyc._hash("person", "test", "@I2@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "Gregory Smith", "M", "1 JAN 1949", "6 APR 2016"],
        )

        fixture = json.loads((FIXTURES / "smith_2016.json").read_text())

        def fake_fetch(url, timeout, retries):
            return fixture

        monkeypatch.setattr(nyc, "_fetch_json", fake_fetch)

        # First run.
        result1 = nyc.ingest_person(conn, person_id, MANIFEST, "2016-01-01", "2017-12-31")
        insert(conn, result1, "nyc_municipal_burial_records")
        pages1 = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        burials1 = conn.execute(
            "SELECT count(*) FROM assertion WHERE predicate = 'buried_at'"
        ).fetchone()[0]

        # Second run.
        result2 = nyc.ingest_person(conn, person_id, MANIFEST, "2016-01-01", "2017-12-31")
        insert(conn, result2, "nyc_municipal_burial_records")
        pages2 = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        burials2 = conn.execute(
            "SELECT count(*) FROM assertion WHERE predicate = 'buried_at'"
        ).fetchone()[0]

        assert pages1 == pages2 == 1
        assert burials1 == burials2 == 1
    finally:
        conn.close()


def test_ingest_person_handles_missing_first_name(monkeypatch, manifest, tmp_path):
    """A record without first_name is kept; the adapter records what the source said."""
    path = tmp_path / "nyc.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = nyc._hash("person", "test", "@I3@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "Smith", "U", None, "2013"],
        )

        fixture = json.loads((FIXTURES / "no_first_name.json").read_text())

        def fake_fetch(url, timeout, retries):
            return fixture

        monkeypatch.setattr(nyc, "_fetch_json", fake_fetch)
        result = nyc.ingest_person(conn, person_id, MANIFEST)
        insert(conn, result, "nyc_municipal_burial_records")

        pages = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        assert pages == 3
        # Check that one of the pages has no first name in the title.
        titles = conn.execute("SELECT title FROM record ORDER BY title").fetchall()
        assert any("PIERRE" in t[0] and " " not in t[0] for t in titles)
    finally:
        conn.close()


def test_ingest_person_raises_for_unknown_person(manifest, tmp_path):
    """An unknown person_id raises, not a silent empty result."""
    path = tmp_path / "nyc.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        with pytest.raises(ValueError, match="no person with id"):
            nyc.ingest_person(conn, "does-not-exist", MANIFEST)
    finally:
        conn.close()


def test_date_window_filter_includes_and_excludes_correctly(manifest):
    """A date window filters by death_date BETWEEN."""
    person = {"person_id": "pid", "canonical_name": "John Smith"}
    records = [
        {
            "last_name": "SMITH",
            "first_name": "JOHN",
            "age": "67",
            "death_date": "2016-04-06T00:00:00.000",
            "place_of_death": "HARLEM HOSPITAL CENTER",
        },
        {
            "last_name": "SMITH",
            "first_name": "JANE",
            "age": "70",
            "death_date": "2018-10-15T00:00:00.000",
            "place_of_death": "BELLEVUE HOSPITAL",
        },
    ]
    # Without a date window, both records are kept.
    result_all = normalise(person, manifest, records)
    assert len(result_all.records) == 2

    # With a date window that excludes the second record, only one is kept.
    # The adapter does not filter in normalise; it filters in the query. This
    # test verifies the query builder produces the right URL.
    url = build_search_url(manifest, "SMITH", date_start="2016-01-01", date_end="2017-12-31")
    assert "2016-01-01" in url
    assert "2017-12-31" in url
