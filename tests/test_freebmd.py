"""The FreeBMD adapter: manifest-driven fetch, HTML parse, canonical rows.

Tests run offline. The payloads below are trimmed shapes of the real FreeBMD
response (verified against the search form on 2026-10-28): the form page
carries hidden 'v' and 'db' fields; the results page carries a table with
headers Surname, First name(s), Age, District, Vol, Page, and section headers
like "Births Mar1850" above each group of results. Fetching is exercised by
monkeypatching urllib; a test that hits the network is a test that fails when
the network does.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from genealogy import freebmd as fb
from genealogy.freebmd import (
    date_window,
    load_manifest,
    normalise,
    parse_results_table,
)
from genealogy.ingest import insert
from genealogy.query import person_report
from genealogy.schema import ddl

MANIFEST = Path(__file__).parent.parent / "sources" / "uk" / "vital-records" / "freebmd.yaml"
FIXTURES = Path(__file__).parent / "fixtures" / "freebmd"


@pytest.fixture(scope="module")
def manifest():
    return load_manifest(MANIFEST)


def test_manifest_is_a_source_descriptor(manifest):
    """The adapter is driven by the file, so its required fields must be present."""
    assert manifest["id"] == "freebmd"
    assert manifest["licence"]["status"] == "needs-check"
    assert manifest["acquisition"]["method"] == "scrape"
    assert manifest["schema"]["mention_predicate"] == "mentioned_in"
    assert manifest["schema"]["confidence"] == "inferred"
    assert manifest["schema"]["method"] == "freebmd_index_match"
    assert manifest["provenance"]["required"] is True
    assert "search" in manifest
    assert manifest["search"]["row_cap"] == 50
    assert manifest["search"]["delay_seconds"] == 2


def test_date_window_uses_event_years_plus_minus_two(manifest):
    person = {"canonical_name": "John Waugh", "birth_date": None, "death_date": None}
    assert date_window(person, [1850], fb._default_window_years(manifest)) == (1848, 1852)
    assert date_window(person, [1850, 1851], fb._default_window_years(manifest)) == (1848, 1853)


def test_date_window_clamps_to_lifespan(manifest):
    person = {
        "canonical_name": "John Waugh",
        "birth_date": "1840",
        "death_date": "1860",
    }
    # Without clamping: (1848, 1852). With lifespan clamp: unchanged.
    assert date_window(person, [1850], fb._default_window_years(manifest)) == (1848, 1852)
    # An event after death: window would be (1868, 1872), clamped to (1868, 1860) -> None.
    assert date_window(person, [1870], fb._default_window_years(manifest)) is None


def test_date_window_returns_none_without_dates():
    person = {"canonical_name": "Nobody", "birth_date": None, "death_date": None}
    assert date_window(person, []) is None


def test_parse_results_table_extracts_headers_and_rows():
    """The parser must extract the table by its header row, not by position."""
    html = """
    <table>
    <tr><th>Surname</th><th>First name(s)</th><th>Age</th><th>District</th><th>Vol</th><th>Page</th></tr>
    <tr><th colspan="6"><font size="+1">Births Mar1850</font></th></tr>
    <tr><td>Waugh</td><td>John Embleton</td><td></td><td>S Shields</td><td>24</td><td>215</td></tr>
    <tr><td>Waugh</td><td>John</td><td></td><td>Haltwhistle</td><td>25</td><td>325</td></tr>
    </table>
    """
    expected_columns = ["Surname", "First name(s)", "Age", "District", "Vol", "Page"]
    headers, rows, section_headers = parse_results_table(html, expected_columns)
    assert headers == expected_columns
    assert len(rows) == 2
    assert rows[0][0] == "Waugh"
    assert rows[0][1] == "John Embleton"
    assert rows[0][3] == "S Shields"
    assert rows[0][4] == "24"
    assert rows[0][5] == "215"
    # Section headers are extracted.
    assert len(section_headers) == 1
    assert "Births Mar1850" in section_headers[0][1]


def test_parse_results_table_raises_on_missing_table():
    """A malformed page must raise, not return an empty list."""
    html = "<html><body>No table here</body></html>"
    expected_columns = ["Surname", "First name(s)", "Age", "District", "Vol", "Page"]
    with pytest.raises(ValueError, match="no table with the expected header row"):
        parse_results_table(html, expected_columns)


def test_parse_results_table_raises_on_reorderd_columns():
    """A column order change must fail loudly, not silently miswrite fields."""
    html = """
    <table>
    <tr><th>District</th><th>Surname</th><th>First name(s)</th><th>Age</th><th>Vol</th><th>Page</th></tr>
    <tr><td>S Shields</td><td>Waugh</td><td>John</td><td></td><td>24</td><td>215</td></tr>
    </table>
    """
    expected_columns = ["Surname", "First name(s)", "Age", "District", "Vol", "Page"]
    with pytest.raises(ValueError, match="no table with the expected header row"):
        parse_results_table(html, expected_columns)


def test_normalise_emits_page_and_mentioned_in_assertion(manifest):
    """The adapter emits a page row and a mentioned_in assertion per entry."""
    person = {"person_id": "local-person-id", "canonical_name": "John Waugh"}
    entries = [
        {
            "Surname": "Waugh",
            "First name(s)": "John Embleton",
            "Age": "",
            "District": "S Shields",
            "Vol": "24",
            "Page": "215",
            "event_type": "Births",
            "quarter": "Mar",
            "year": 1850,
        }
    ]
    result = normalise(person, manifest, entries, form_url="https://example.test/search")
    assert len(result.records) == 1
    row = result.records[0]
    assert row["source_id"] == "freebmd"
    assert "Births Mar1850" in row["title"]
    assert "Waugh" in row["title"]
    assert "John Embleton" in row["title"]
    assert "S Shields" in row["title"]
    assert row["record_date"] == "Mar1850"
    assert "Births|1850|Mar|Waugh|John Embleton|S Shields|24|215" in row["record_key"]

    assert len(result.assertions) == 1
    assertion = result.assertions[0]
    assert assertion["subject_id"] == "local-person-id"
    assert assertion["predicate"] == "mentioned_in"
    assert assertion["object_id"] == row["record_id"]
    assert assertion["source_id"] == "freebmd"
    assert assertion["confidence"] == "inferred"
    assert assertion["method"] == "freebmd_index_match"


def test_normalise_deduplicates_pages_by_id(manifest):
    """Re-running the same entries produces the same page_id."""
    person = {"person_id": "pid", "canonical_name": "John Waugh"}
    entries = [
        {
            "Surname": "Waugh",
            "First name(s)": "John",
            "Age": "",
            "District": "S Shields",
            "Vol": "24",
            "Page": "215",
            "event_type": "Births",
            "quarter": "Mar",
            "year": 1850,
        },
        {
            "Surname": "Waugh",
            "First name(s)": "John",
            "Age": "",
            "District": "S Shields",
            "Vol": "24",
            "Page": "215",
            "event_type": "Births",
            "quarter": "Mar",
            "year": 1850,
        },
    ]
    result = normalise(person, manifest, entries)
    assert len(result.records) == 1
    assert len(result.assertions) == 1


def test_normalise_idempotent_on_record_id(manifest):
    """Re-running the same entries produces the same page_id."""
    person = {"person_id": "pid", "canonical_name": "John Waugh"}
    entries = [
        {
            "Surname": "Waugh",
            "First name(s)": "John",
            "Age": "",
            "District": "S Shields",
            "Vol": "24",
            "Page": "215",
            "event_type": "Births",
            "quarter": "Mar",
            "year": 1850,
        }
    ]
    a = normalise(person, manifest, entries)
    b = normalise(person, manifest, entries)
    assert a.records[0]["record_id"] == b.records[0]["record_id"]
    assert a.assertions[0]["assertion_id"] == b.assertions[0]["assertion_id"]


def test_ingest_person_end_to_end_with_monkeypatched_network(monkeypatch, manifest, tmp_path):
    """The full pipeline: person lookup, fetch form, submit search, parse, insert, report."""
    path = tmp_path / "fb.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = fb._hash("person", "test", "@I1@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "John Waugh", "M", "12 MAR 1840", "25 DEC 1900"],
        )
        event_id = fb._hash("event", person_id, "Birth", "12 MAR 1840", None)
        conn.execute(
            'INSERT INTO "event" (event_id, type, date_start, date_end, place_id) '
            "VALUES (?, ?, ?, ?, ?)",
            [event_id, "Birth", "12 MAR 1840", None, None],
        )
        conn.execute(
            'INSERT INTO "participation" (event_id, person_id, role) VALUES (?, ?, ?)',
            [event_id, person_id, "principal"],
        )

        # Monkeypatch the network calls.
        def fake_fetch_html(url, data, headers, timeout, retries):
            if data is None:
                # Form page.
                return (FIXTURES / "search_form.html").read_text(encoding="utf-8")
            # Results page.
            return (FIXTURES / "search_results.html").read_text(encoding="utf-8")

        monkeypatch.setattr(fb, "_fetch_html", fake_fetch_html)
        monkeypatch.setattr(fb.time, "sleep", lambda seconds: None)

        result = fb.ingest_person(conn, person_id, MANIFEST)
        insert(conn, result, "freebmd")

        pages = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        assert pages > 0
        mentions = conn.execute(
            "SELECT count(*) FROM assertion WHERE predicate = 'mentioned_in'"
        ).fetchone()[0]
        assert mentions == pages

        report = person_report(conn, person_id)
        assert report is not None
        assert "mentioned in" in report
        assert "Waugh" in report
        assert "freebmd" in report
        assert "freebmd_index_match" in report
    finally:
        conn.close()


def test_ingest_person_returns_empty_when_no_date_signal(monkeypatch, manifest, tmp_path):
    """A person with no events and no dates has no window; nothing is fetched."""
    path = tmp_path / "fb.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = fb._hash("person", "test", "@I9@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "Unknown Person", "U", None, None],
        )

        def should_not_be_called(*args, **kwargs):
            raise AssertionError("network must not be called when there is no date signal")

        monkeypatch.setattr(fb, "_fetch_html", should_not_be_called)
        result = fb.ingest_person(conn, person_id, MANIFEST)
        assert result.records == []
        assert result.assertions == []
    finally:
        conn.close()


def test_ingest_person_raises_for_unknown_person(manifest, tmp_path):
    path = tmp_path / "fb.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        with pytest.raises(ValueError):
            fb.ingest_person(conn, "does-not-exist", MANIFEST)
    finally:
        conn.close()


def test_row_cap_reports_truncation(monkeypatch, manifest, tmp_path):
    """When the row cap is exceeded, the result reports the truncation."""
    path = tmp_path / "fb.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = fb._hash("person", "test", "@I2@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "John Waugh", "M", "12 MAR 1840", "25 DEC 1900"],
        )
        event_id = fb._hash("event", person_id, "Birth", "12 MAR 1840", None)
        conn.execute(
            'INSERT INTO "event" (event_id, type, date_start, date_end, place_id) '
            "VALUES (?, ?, ?, ?, ?)",
            [event_id, "Birth", "12 MAR 1840", None, None],
        )
        conn.execute(
            'INSERT INTO "participation" (event_id, person_id, role) VALUES (?, ?, ?)',
            [event_id, person_id, "principal"],
        )

        # Monkeypatch to return a large result set.
        def fake_fetch_html(url, data, headers, timeout, retries):
            if data is None:
                return (FIXTURES / "search_form.html").read_text(encoding="utf-8")
            return (FIXTURES / "search_results.html").read_text(encoding="utf-8")

        monkeypatch.setattr(fb, "_fetch_html", fake_fetch_html)
        monkeypatch.setattr(fb.time, "sleep", lambda seconds: None)

        # Override the row cap to a small number.
        monkeypatch.setattr(fb, "_default_row_cap", lambda m: 2)

        result = fb.ingest_person(conn, person_id, MANIFEST)
        # The result should have at most 2 pages.
        assert len(result.records) <= 2
        # The result should report the truncation.
        assert any(s.get("reason") == "row_cap_exceeded" for s in result.skipped)
    finally:
        conn.close()


def test_rerun_is_noop(manifest, tmp_path):
    """Re-running the same ingest produces the same row count (idempotency)."""
    path = tmp_path / "fb.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = fb._hash("person", "test", "@I3@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "John Waugh", "M", "12 MAR 1840", "25 DEC 1900"],
        )

        entries = [
            {
                "Surname": "Waugh",
                "First name(s)": "John",
                "Age": "",
                "District": "S Shields",
                "Vol": "24",
                "Page": "215",
                "event_type": "Births",
                "quarter": "Mar",
                "year": 1850,
            }
        ]
        result1 = normalise(
            {"person_id": person_id, "canonical_name": "John Waugh"}, manifest, entries
        )
        insert(conn, result1, "freebmd")
        count1 = conn.execute("SELECT count(*) FROM record").fetchone()[0]

        result2 = normalise(
            {"person_id": person_id, "canonical_name": "John Waugh"}, manifest, entries
        )
        insert(conn, result2, "freebmd")
        count2 = conn.execute("SELECT count(*) FROM record").fetchone()[0]

        assert count1 == count2
    finally:
        conn.close()
