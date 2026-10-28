"""The Chronicling America adapter: manifest-driven fetch, post-filter, canonical rows.

Tests run offline. The payloads below are trimmed shapes of the real LOC
response (verified against the collections API on 2026-10-26): search
results carry ``id``, ``url``, ``title``, ``date``, ``image_url`` and
``word_coordinates_url``; the word-coordinates JSON carries
``relevant_snippet`` with ``[[tag]]`` markers around matched words.
Fetching is exercised by monkeypatching urllib; a test that hits the
network is a test that fails when the network does.
"""

from __future__ import annotations

import http.client
from pathlib import Path

import duckdb
import pytest

from genealogy import chronicling as ca
from genealogy.chronicling import (
    build_search_url,
    date_window,
    load_manifest,
    normalise,
    snippet_mentions_name,
)
from genealogy.ingest import insert
from genealogy.query import person_report
from genealogy.schema import ddl

MANIFEST = Path(__file__).parent.parent / "sources" / "chronicling-america.yaml"


@pytest.fixture(scope="module")
def manifest():
    return load_manifest(MANIFEST)


def test_manifest_is_a_source_descriptor(manifest):
    """The adapter is driven by the file, so its required fields must be present."""
    assert manifest["id"] == "chronicling_america"
    assert manifest["licence"]["status"] == "open"
    assert manifest["acquisition"]["method"] == "api"
    assert manifest["acquisition"]["date_window_years"] == 2
    assert manifest["acquisition"]["row_cap"] == 160
    assert manifest["schema"]["mention_predicate"] == "mentioned_in"
    assert manifest["schema"]["confidence"] == "inferred"
    assert manifest["schema"]["method"] == "chronicling_america_name_match"
    assert manifest["provenance"]["required"] is True


def test_date_window_uses_event_years_plus_minus_two(manifest):
    person = {"canonical_name": "William Waugh", "birth_date": None, "death_date": None}
    assert date_window(person, [1820], ca._default_window_years(manifest)) == (1818, 1822)
    assert date_window(person, [1820, 1821], ca._default_window_years(manifest)) == (1818, 1823)


def test_date_window_clamps_to_lifespan(manifest):
    person = {
        "canonical_name": "William Waugh",
        "birth_date": "1800",
        "death_date": "1825",
    }
    # Without clamping: (1818, 1822). With lifespan clamp: (1818, 1822) - unchanged here.
    assert date_window(person, [1820], ca._default_window_years(manifest)) == (1818, 1822)
    # An event after death: window would be (1828, 1832), clamped to (1828, 1825) -> None.
    assert date_window(person, [1830], ca._default_window_years(manifest)) is None
    # An event before birth: window would be (1788, 1792), clamped to (1800, 1792) -> None.
    assert date_window(person, [1790], ca._default_window_years(manifest)) is None
    # A window that straddles the lifespan: clamped at both ends.
    assert date_window(person, [1795, 1830], ca._default_window_years(manifest)) == (1800, 1825)
    # The clamp must actually bite: a post-death event with a wide window.
    person_wide = {
        "canonical_name": "X",
        "birth_date": "1800",
        "death_date": "1810",
    }
    # Window would be (1828, 1832); clamped to (1828, 1810) -> None because start > end.
    assert date_window(person_wide, [1830], ca._default_window_years(manifest)) is None


def test_date_window_returns_none_without_dates():
    person = {"canonical_name": "Nobody", "birth_date": None, "death_date": None}
    assert date_window(person, []) is None


def test_build_search_url_uses_manifest_endpoint_and_params(manifest):
    url = build_search_url(manifest, "William Waugh", (1818, 1822))
    assert "loc.gov/collections/chronicling-america" in url
    assert "fo=json" in url
    assert "sort=date" in url
    assert "dates=1818%2F1822" in url
    assert "q=%22William+Waugh%22" in url or "q=%22William%20Waugh%22" in url
    assert "c=160" in url


def test_build_search_url_respects_row_cap_override(manifest):
    url = build_search_url(manifest, "William Waugh", (1818, 1822), row_cap=5)
    assert "c=5" in url


def test_snippet_mentions_name_accepts_tagged_match():
    snippet = (
        "... under the penally of lb*law. [[tag]]WILLIAM[[/tag]] [[tag]]WAUGH[[/tag]] "
        "may 9 31 Geo. S. TTorfgh, ..."
    )
    assert snippet_mentions_name(snippet, "William Waugh") is True


def test_snippet_mentions_name_is_case_insensitive():
    snippet = "... [[tag]]william[[/tag]] [[tag]]waugh[[/tag]] ..."
    assert snippet_mentions_name(snippet, "WILLIAM WAUGH") is True


def test_snippet_mentions_name_handles_single_tagged_span():
    snippet = "... [[tag]]William Waugh[[/tag]] was seen at the tavern ..."
    assert snippet_mentions_name(snippet, "William Waugh") is True


def test_snippet_mentions_name_rejects_description_without_the_name():
    """The post-filter exists because description is NOT the matching text.

    A description-style blob that lacks the name must be rejected; that is
    the bug the post-filter exists to prevent.
    """
    description_blob = (
        "Alexandria, March 20. Arrived yesterday the ship Orion from Liverpool. "
        "The subscriber intends to commence the printing of the Daily Advertiser "
        "with renewed spirit. Public patronage respectfully solicited."
    )
    assert snippet_mentions_name(description_blob, "William Waugh") is False


def test_snippet_mentions_name_survives_a_line_break_between_the_tagged_words():
    """OCR is laid out in columns, so a two-word name can arrive across a newline.

    A literal substring test drops this, and it drops it silently: the run reports
    no mentions rather than an error, which looks exactly like a name that simply
    is not in the collection.
    """
    snippet = "... [[tag]]WILLIAM[[/tag]]\n[[tag]]WAUGH[[/tag]]\nmay 9 31 Geo. ..."
    assert snippet_mentions_name(snippet, "William Waugh") is True


def test_snippet_mentions_name_survives_extra_spacing_after_tag_removal():
    snippet = "... [[tag]]WILLIAM[[/tag]]   [[tag]]WAUGH[[/tag]] ..."
    assert snippet_mentions_name(snippet, "  William   Waugh  ") is True


def test_snippet_mentions_name_handles_empty_inputs():
    assert snippet_mentions_name(None, "William Waugh") is False
    assert snippet_mentions_name("", "William Waugh") is False
    assert snippet_mentions_name("anything", "") is False
    assert snippet_mentions_name("anything", None) is False


SEARCH_RESULT_WITH_COORDS = {
    "id": "http://www.loc.gov/resource/sn83026170/1821-05-10/ed-1/?sp=3",
    "url": "http://www.loc.gov/resource/sn83026170/1821-05-10/ed-1/?sp=3",
    "title": "Alexandria gazette & daily advertiser",
    "date": "1821-05-10",
    "image_url": "https://chroniclingamerica.loc.gov/iiif/2/some-image/full/pct:25/0/default.jpg",
    "word_coordinates_url": "https://www.loc.gov/word-coords/some-id",
    "description": "unrelated OCR chunk that does not contain the name",
    "location_state": "District of Columbia",
    "batch": "some_batch",
    "partof": "chronicling-america",
}

SEARCH_RESULT_WITHOUT_COORDS = {
    "id": "http://www.loc.gov/resource/sn00000000/1820-01-01/ed-1/?sp=1",
    "url": "http://www.loc.gov/resource/sn00000000/1820-01-01/ed-1/?sp=1",
    "title": "Some other paper",
    "date": "1820-01-01",
}


def test_normalise_emits_record_and_mentioned_in_assertion(manifest):
    person = {"person_id": "local-person-id", "canonical_name": "William Waugh"}
    verified = [
        (
            SEARCH_RESULT_WITH_COORDS,
            "[[tag]]WILLIAM[[/tag]] [[tag]]WAUGH[[/tag]] may 9 31 Geo.",
        )
    ]
    result = normalise(person, manifest, verified)
    assert len(result.records) == 1
    record = result.records[0]
    assert record["source_id"] == "chronicling_america"
    assert record["record_kind"] == "newspaper_page"
    assert record["title"] == "Alexandria gazette & daily advertiser"
    assert record["record_date"] == "1821-05-10"
    assert "[[tag]]WILLIAM[[/tag]]" in record["snippet"]
    assert record["record_key"] == SEARCH_RESULT_WITH_COORDS["id"]

    assert len(result.assertions) == 1
    assertion = result.assertions[0]
    assert assertion["subject_id"] == "local-person-id"
    assert assertion["predicate"] == "mentioned_in"
    assert assertion["object_id"] == record["record_id"]
    assert assertion["source_id"] == "chronicling_america"
    assert assertion["source_record_id"] == record["record_url"]
    assert assertion["confidence"] == "inferred"
    assert assertion["method"] == "chronicling_america_name_match"


def test_normalise_deduplicates_records_by_id(manifest):
    person = {"person_id": "pid", "canonical_name": "William Waugh"}
    verified = [
        (SEARCH_RESULT_WITH_COORDS, "snippet one"),
        (SEARCH_RESULT_WITH_COORDS, "snippet two"),
    ]
    result = normalise(person, manifest, verified)
    assert len(result.records) == 1
    assert len(result.assertions) == 1


def test_normalise_idempotent_on_record_id(manifest):
    """Re-running the same verified hits produces the same record_id."""
    person = {"person_id": "pid", "canonical_name": "William Waugh"}
    verified = [(SEARCH_RESULT_WITH_COORDS, "snippet")]
    a = normalise(person, manifest, verified)
    b = normalise(person, manifest, verified)
    assert a.records[0]["record_id"] == b.records[0]["record_id"]
    assert a.assertions[0]["assertion_id"] == b.assertions[0]["assertion_id"]


def test_post_filter_drops_results_without_word_coordinates(monkeypatch, manifest):
    """A result that lacks word_coordinates_url is skipped, not a crash."""
    results = [SEARCH_RESULT_WITHOUT_COORDS, SEARCH_RESULT_WITH_COORDS]

    def fake_fetch(url, timeout, retries):
        return {"relevant_snippet": "[[tag]]WILLIAM[[/tag]] [[tag]]WAUGH[[/tag]]"}

    monkeypatch.setattr(ca, "_fetch_json", fake_fetch)
    kept = ca._post_filter(results, "William Waugh", manifest, timeout=5, retries=0)
    assert len(kept) == 1
    assert kept[0][0] is SEARCH_RESULT_WITH_COORDS


def test_post_filter_drops_results_whose_snippet_lacks_the_name(monkeypatch, manifest):
    """A word-coordinates fetch that returns an unrelated snippet is rejected."""
    results = [SEARCH_RESULT_WITH_COORDS]

    def fake_fetch(url, timeout, retries):
        return {"relevant_snippet": "the ship Orion arrived from Liverpool with cargo"}

    monkeypatch.setattr(ca, "_fetch_json", fake_fetch)
    kept = ca._post_filter(results, "William Waugh", manifest, timeout=5, retries=0)
    assert kept == []


def test_post_filter_tolerates_fetch_failures(monkeypatch, manifest):
    """A network failure for one result does not abort the batch."""
    results = [SEARCH_RESULT_WITH_COORDS]

    def fake_fetch(url, timeout, retries):
        raise OSError("network down")

    monkeypatch.setattr(ca, "_fetch_json", fake_fetch)
    kept = ca._post_filter(results, "William Waugh", manifest, timeout=5, retries=0)
    assert kept == []


def test_fetch_json_retries_a_truncated_read(monkeypatch):
    """A short read is a transport failure, not a reason to crash the run.

    ``IncompleteRead`` arrives when the server closes before the declared
    ``Content-Length``. It is an ``http.client`` error, not an ``OSError``, so a
    plain ``except OSError`` misses it. Observed against the real API at the
    160-row cap on 2026-10-27.
    """
    calls = {"n": 0}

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
        calls["n"] += 1
        if calls["n"] == 1:
            raise http.client.IncompleteRead(b"partial", 100)
        return FakeResponse(b'{"results": []}')

    monkeypatch.setattr(ca.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(ca.time, "sleep", lambda seconds: None)
    payload = ca._fetch_json("https://example.test/", timeout=5, retries=1)
    assert payload == {"results": []}
    assert calls["n"] == 2


def test_ingest_person_end_to_end_with_monkeypatched_network(monkeypatch, manifest, tmp_path):
    """The full pipeline: person lookup, search, post-filter, insert, report."""
    path = tmp_path / "ca.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = ca._hash("person", "test", "@I1@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "William Waugh", "M", "12 MAR 1775", "25 DEC 1825"],
        )
        event_id = ca._hash("event", person_id, "Other", "21 MAR 1820", None)
        conn.execute(
            'INSERT INTO "event" (event_id, type, date_start, date_end, place_id) '
            "VALUES (?, ?, ?, ?, ?)",
            [event_id, "Enslavement Article for Runaway/Fugitive", "21 MAR 1820", None, None],
        )
        conn.execute(
            'INSERT INTO "participation" (event_id, person_id, role) VALUES (?, ?, ?)',
            [event_id, person_id, "principal"],
        )

        def fake_fetch(url, timeout, retries):
            if "word-coords" in url:
                return {"relevant_snippet": "[[tag]]WILLIAM[[/tag]] [[tag]]WAUGH[[/tag]]"}
            return {"results": [SEARCH_RESULT_WITH_COORDS, SEARCH_RESULT_WITHOUT_COORDS]}

        monkeypatch.setattr(ca, "_fetch_json", fake_fetch)
        result = ca.ingest_person(conn, person_id, MANIFEST)
        insert(conn, result, "chronicling_america")

        records = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        assert records == 1
        mentions = conn.execute(
            "SELECT count(*) FROM assertion WHERE predicate = 'mentioned_in'"
        ).fetchone()[0]
        assert mentions == 1

        report = person_report(conn, person_id)
        assert report is not None
        assert "mentioned in" in report
        assert "Alexandria gazette" in report
        assert "1821-05-10" in report
        # The report shows readable OCR text: the matched words survive, the API's
        # [[tag]] markers do not.
        assert "WILLIAM WAUGH" in report
        assert "[[tag]]" not in report
        assert "chronicling_america" in report
        assert "chronicling_america_name_match" in report
    finally:
        conn.close()


def test_ingest_person_returns_empty_when_no_date_signal(monkeypatch, manifest, tmp_path):
    """A person with no events and no dates has no window; nothing is fetched."""
    path = tmp_path / "ca.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = ca._hash("person", "test", "@I9@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "Unknown Person", "U", None, None],
        )

        def should_not_be_called(*args, **kwargs):
            raise AssertionError("network must not be called when there is no date signal")

        monkeypatch.setattr(ca, "_fetch_json", should_not_be_called)
        result = ca.ingest_person(conn, person_id, MANIFEST)
        assert result.records == []
        assert result.assertions == []
    finally:
        conn.close()


def test_ingest_person_raises_for_unknown_person(manifest, tmp_path):
    path = tmp_path / "ca.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        with pytest.raises(ValueError):
            ca.ingest_person(conn, "does-not-exist", MANIFEST)
    finally:
        conn.close()
