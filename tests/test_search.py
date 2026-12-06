"""The generic search engine: manifest-driven fetch, post-filter, canonical rows.

Tests run offline. The payloads below are trimmed shapes of the real responses
(verified against the APIs). Fetching is exercised by monkeypatching urllib; a
test that hits the network is a test that fails when the network does not.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from genealogy import search as search_module
from genealogy.ingest import insert
from genealogy.schema import ddl

# Stored IA response shape (verified against the advancedsearch endpoint).
IA_RESPONSE = {
    "response": {
        "numFound": 2,
        "docs": [
            {
                "identifier": "book1",
                "title": "History of William Waugh",
                "year": "1850",
                "mediatype": "texts",
                "creator": ["John Smith"],
                "description": "A biography of William Waugh, the early settler.",
            },
            {
                "identifier": "book2",
                "title": "Unrelated Book",
                "year": "1860",
                "mediatype": "texts",
                "creator": ["Jane Doe"],
                "description": "A book about someone else entirely.",
            },
        ],
    }
}

# Stored NARA response shape. Taken from the API v2 documentation, NOT verified
# live: the endpoint needs an API key. The engine fails loudly on a wrong
# envelope, so the first keyed run is the check.
NARA_RESPONSE = {
    "result": [
        {
            "naId": "12345",
            "title": "William Waugh Pension Record",
            "inclusiveStartDate": "1861",
            "scopeAndContentNote": "Pension record for William Waugh, Civil War veteran.",
        },
        {
            "naId": "67890",
            "title": "Unrelated Record",
            "inclusiveStartDate": "1870",
            "scopeAndContentNote": "A record about someone else.",
        },
    ]
}


@pytest.fixture(scope="module")
def ia_manifest():
    return search_module.load_manifest(
        Path(__file__).parent.parent / "sources" / "us" / "archives" / "internet-archive.yaml"
    )


@pytest.fixture(scope="module")
def nara_manifest():
    return search_module.load_manifest(
        Path(__file__).parent.parent / "sources" / "us" / "archives" / "nara-catalog.yaml"
    )


def test_ia_manifest_has_search_block(ia_manifest):
    """The IA manifest declares a search: block."""
    assert "search" in ia_manifest
    assert ia_manifest["search"]["url"] == "https://archive.org/advancedsearch.php"
    assert ia_manifest["search"]["auth"]["type"] == "none"
    assert ia_manifest["search"]["results_path"] == "response.docs"


def test_nara_manifest_has_search_block(nara_manifest):
    """The NARA manifest declares a search: block with auth."""
    assert "search" in nara_manifest
    assert nara_manifest["search"]["url"] == "https://catalog.archives.gov/api/v2"
    assert nara_manifest["search"]["auth"]["type"] == "api_key"
    assert nara_manifest["search"]["auth"]["env_var"] == "NARA_API_KEY"
    assert nara_manifest["search"]["results_path"] == "result"


def test_nara_missing_key_refuses_before_any_request(nara_manifest, tmp_path, monkeypatch):
    """With no key in the environment, the command refuses before making any request."""
    # Ensure the env var is not set.
    monkeypatch.delenv("NARA_API_KEY", raising=False)
    path = tmp_path / "nara.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = search_module._hash("person", "test", "@I1@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "William Waugh", "M", "1775", "1852"],
        )

        def should_not_be_called(*args, **kwargs):
            raise AssertionError("network must not be called when the key is missing")

        monkeypatch.setattr(search_module, "_fetch_json", should_not_be_called)
        with pytest.raises(ValueError, match="NARA_API_KEY"):
            search_module.ingest_person(
                conn,
                person_id,
                Path(__file__).parent.parent / "sources" / "us" / "archives" / "nara-catalog.yaml",
            )
        # Nothing was written.
        records = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        assert records == 0
    finally:
        conn.close()


def test_post_filter_drops_records_without_the_name(ia_manifest):
    """The post-filter drops a record that does not contain the name."""
    search_block = ia_manifest["search"]
    results = IA_RESPONSE["response"]["docs"]
    kept = search_module._post_filter(results, "William Waugh", search_block)
    # Only the first record contains "William Waugh" in its metadata.
    assert len(kept) == 1
    assert kept[0]["identifier"] == "book1"


def test_post_filter_keeps_records_with_the_name(nara_manifest):
    """The post-filter keeps a record that contains the name."""
    search_block = nara_manifest["search"]
    results = NARA_RESPONSE["result"]
    kept = search_module._post_filter(results, "William Waugh", search_block)
    # Only the first record contains "William Waugh" in its metadata.
    assert len(kept) == 1
    assert kept[0]["naId"] == "12345"


def test_normalise_emits_record_and_name_lead_assertion(ia_manifest):
    """The engine emits a record row and a name_lead assertion per verified hit.

    A generic search hit is a name match in the source's own index, so the claim
    it writes is the weak one. Evidence predicates come from adapters that read
    the record; see test_leads.py for the review gate over these.
    """
    person = {"person_id": "local-person-id", "canonical_name": "William Waugh"}
    verified = [IA_RESPONSE["response"]["docs"][0]]
    result = search_module.normalise(person, ia_manifest, verified)
    assert len(result.records) == 1
    record = result.records[0]
    assert record["source_id"] == "internet_archive"
    assert record["record_kind"] == "book"
    assert record["title"] == "History of William Waugh"
    assert record["record_date"] == "1850"
    assert record["record_key"] == "book1"
    assert record["record_url"] == "https://archive.org/details/book1"

    assert len(result.assertions) == 1
    assertion = result.assertions[0]
    assert assertion["subject_id"] == "local-person-id"
    assert assertion["predicate"] == "name_lead"
    assert assertion["object_id"] == record["record_id"]
    assert assertion["source_id"] == "internet_archive"
    assert assertion["source_record_id"] == record["record_url"]
    assert assertion["confidence"] == "inferred"
    assert assertion["method"] == "internet_archive_metadata_match"


def test_idempotency_two_runs_same_row_count(ia_manifest, tmp_path, monkeypatch):
    """Two runs produce the same row count (ON CONFLICT DO NOTHING)."""
    path = tmp_path / "ia.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = search_module._hash("person", "test", "@I1@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "William Waugh", "M", "1775", "1852"],
        )
        event_id = search_module._hash("event", person_id, "Other", "1820", None)
        conn.execute(
            'INSERT INTO "event" (event_id, type, date_start, date_end, place_id) '
            "VALUES (?, ?, ?, ?, ?)",
            [event_id, "Some Event", "1820", None, None],
        )
        conn.execute(
            'INSERT INTO "participation" (event_id, person_id, role) VALUES (?, ?, ?)',
            [event_id, person_id, "principal"],
        )

        def fake_fetch(url, headers, timeout, retries):
            return IA_RESPONSE

        monkeypatch.setattr(search_module, "_fetch_json", fake_fetch)
        manifest_path = (
            Path(__file__).parent.parent / "sources" / "us" / "archives" / "internet-archive.yaml"
        )
        # First run.
        result1 = search_module.ingest_person(conn, person_id, manifest_path)
        insert(conn, result1, "internet_archive")
        records1 = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        assertions1 = conn.execute(
            "SELECT count(*) FROM assertion WHERE predicate = 'name_lead'"
        ).fetchone()[0]

        # Second run.
        result2 = search_module.ingest_person(conn, person_id, manifest_path)
        insert(conn, result2, "internet_archive")
        records2 = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        assertions2 = conn.execute(
            "SELECT count(*) FROM assertion WHERE predicate = 'name_lead'"
        ).fetchone()[0]

        # Same row count.
        assert records1 == records2
        assert assertions1 == assertions2
        assert records1 == 1  # Only one record passed the post-filter.
        assert assertions1 == 1
    finally:
        conn.close()


def test_determinism_records_written_in_stable_order(ia_manifest):
    """Records are written in a stable order regardless of response order."""
    person = {"person_id": "pid", "canonical_name": "William Waugh"}
    # Reverse the order.
    verified = list(reversed(IA_RESPONSE["response"]["docs"]))
    result = search_module.normalise(person, ia_manifest, verified)
    # The first record (by sorted identifier) should be first.
    assert result.records[0]["record_key"] == "book1"


def test_malformed_response_missing_envelope_fails_without_writing_rows(
    ia_manifest, tmp_path, monkeypatch
):
    """A malformed response (missing envelope) fails without writing rows."""
    path = tmp_path / "ia.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = search_module._hash("person", "test", "@I1@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "William Waugh", "M", "1775", "1852"],
        )
        event_id = search_module._hash("event", person_id, "Other", "1820", None)
        conn.execute(
            'INSERT INTO "event" (event_id, type, date_start, date_end, place_id) '
            "VALUES (?, ?, ?, ?, ?)",
            [event_id, "Some Event", "1820", None, None],
        )
        conn.execute(
            'INSERT INTO "participation" (event_id, person_id, role) VALUES (?, ?, ?)',
            [event_id, person_id, "principal"],
        )

        def fake_fetch(url, headers, timeout, retries):
            # Missing the "response" envelope.
            return {"docs": []}

        monkeypatch.setattr(search_module, "_fetch_json", fake_fetch)
        manifest_path = (
            Path(__file__).parent.parent / "sources" / "us" / "archives" / "internet-archive.yaml"
        )
        with pytest.raises(ValueError, match="results_path"):
            search_module.ingest_person(conn, person_id, manifest_path)
        # Nothing was written.
        records = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        assert records == 0
    finally:
        conn.close()


def test_malformed_response_results_not_a_list_fails_without_writing_rows(
    ia_manifest, tmp_path, monkeypatch
):
    """A malformed response (results not a list) fails without writing rows."""
    path = tmp_path / "ia.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = search_module._hash("person", "test", "@I1@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "William Waugh", "M", "1775", "1852"],
        )
        event_id = search_module._hash("event", person_id, "Other", "1820", None)
        conn.execute(
            'INSERT INTO "event" (event_id, type, date_start, date_end, place_id) '
            "VALUES (?, ?, ?, ?, ?)",
            [event_id, "Some Event", "1820", None, None],
        )
        conn.execute(
            'INSERT INTO "participation" (event_id, person_id, role) VALUES (?, ?, ?)',
            [event_id, person_id, "principal"],
        )

        def fake_fetch(url, headers, timeout, retries):
            # results_path points to a dict, not a list.
            return {"response": {"docs": {"not": "a list"}}}

        monkeypatch.setattr(search_module, "_fetch_json", fake_fetch)
        manifest_path = (
            Path(__file__).parent.parent / "sources" / "us" / "archives" / "internet-archive.yaml"
        )
        with pytest.raises(ValueError, match="results_path"):
            search_module.ingest_person(conn, person_id, manifest_path)
        # Nothing was written.
        records = conn.execute("SELECT count(*) FROM record").fetchone()[0]
        assert records == 0
    finally:
        conn.close()


def test_missing_field_does_not_raise(ia_manifest):
    """A mapping declared in the manifest with a field the response lacks must not raise."""
    person = {"person_id": "pid", "canonical_name": "William Waugh"}
    # A result that lacks the "year" field (declared as the date field).
    result_without_year = {
        "identifier": "book3",
        "title": "Another William Waugh Book",
        "mediatype": "texts",
        "creator": ["Someone"],
        "description": "About William Waugh.",
    }
    verified = [result_without_year]
    # This should not raise.
    result = search_module.normalise(person, ia_manifest, verified)
    assert len(result.records) == 1
    record = result.records[0]
    assert record["record_date"] is None  # Missing field becomes None.


def test_text_contains_name_case_insensitive():
    """The post-filter is case-insensitive."""
    assert search_module._text_contains_name("WILLIAM WAUGH", "william waugh") is True
    assert search_module._text_contains_name("william waugh", "WILLIAM WAUGH") is True
    assert search_module._text_contains_name("William Waugh", "William Waugh") is True


def test_text_contains_name_handles_whitespace():
    """The post-filter collapses whitespace."""
    assert search_module._text_contains_name("William  Waugh", "William Waugh") is True
    assert search_module._text_contains_name("William\nWaugh", "William Waugh") is True


def test_text_contains_name_rejects_unrelated():
    """The post-filter rejects text that does not contain the name."""
    assert search_module._text_contains_name("unrelated text", "William Waugh") is False


def test_row_cap_placeholder_reaches_the_request(ia_manifest):
    """{row_cap} is substituted, so the declared cap reaches the API."""
    params = search_module._build_query_params(ia_manifest["search"], "William Waugh", None, 50)
    assert params["rows"] == "50"


def test_unsubstituted_placeholder_raises_rather_than_being_sent():
    """A parameter placeholder the engine does not know must fail, not ship.

    Asking the real Internet Archive for rows={row_cap} answers a well-formed
    envelope reporting 701 matches and zero documents: a green run that means
    nothing. The engine refuses instead.
    """
    search_block = {"params": {"q": "{name}", "rows": "{row_cap}", "sort": "{unknown_thing}"}}
    with pytest.raises(ValueError, match="unknown_thing"):
        search_module._build_query_params(search_block, "William Waugh", None, 50)


def test_year_placeholder_without_a_dated_event_raises():
    """A window placeholder the person cannot bound is a manifest that cannot be honoured."""
    search_block = {"params": {"q": "{name}", "from": "{year_start}"}}
    with pytest.raises(ValueError, match="year_start"):
        search_module._build_query_params(search_block, "William Waugh", None, 50)


def test_response_reporting_matches_but_returning_none_raises(ia_manifest):
    """A wrong results_path must not read as 'this person is not in the collection'."""
    payload = {"response": {"numFound": 701, "docs": []}}
    with pytest.raises(ValueError, match="701"):
        search_module._reject_silent_empty(payload, [], ia_manifest["search"], "Evelyn Waugh")


def test_empty_response_with_zero_total_is_not_an_error(ia_manifest):
    """A genuine miss stays a miss."""
    payload = {"response": {"numFound": 0, "docs": []}}
    search_module._reject_silent_empty(payload, [], ia_manifest["search"], "Nobody Here")


def test_response_without_total_path_is_left_alone():
    """Without a declared total the engine cannot tell, so it does not guess."""
    payload = {"response": {"docs": []}}
    search_module._reject_silent_empty(
        payload, [], {"results_path": "response.docs"}, "Nobody Here"
    )


def test_list_values_collapse_to_one_value(ia_manifest):
    """A field the API returns as an array must not reach the citation as a list."""
    hit = {"identifier": "item1", "title": ["A Book"], "year": ["1899"], "creator": ["Someone"]}
    record = search_module._record_row(hit, ia_manifest["search"], "internet_archive")
    assert record["title"] == "A Book"
    assert record["record_date"] == "1899"
    assert record["record_url"] == "https://archive.org/details/item1"


# An SRU searchRetrieveResponse as Delpher's KB endpoint answers it. Trimmed to two
# records; verified against https://jsru.kb.nl/sru/sru?operation=searchRetrieve&query=jansen
# on 2026-11-01. Delpher returns Dublin Core only: title, identifier, date, rights,
# language. It never returns the passage that matched, so a hit cannot be text-checked.
SRU_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<srw:searchRetrieveResponse xmlns:srw="http://www.loc.gov/zing/srw/"
    xmlns:dc="http://purl.org/dc/elements/1.1/">
  <srw:version>1.1</srw:version>
  <srw:numberOfRecords>2</srw:numberOfRecords>
  <srw:records>
    <srw:record>
      <srw:recordSchema>info:srw/schema/1/dc-v1.1</srw:recordSchema>
      <srw:recordData>
        <dc:date>1966/04/10 00:00:00</dc:date>
        <dc:identifier>http://resolver.kb.nl/resolve?urn=anp:1966:04:10:15:mpeg21</dc:identifier>
        <dc:title>ANP Nieuwsbericht - 10-04-1966 - 15</dc:title>
        <dc:creator>Waugh, William</dc:creator>
        <dc:creator>Smith, John</dc:creator>
      </srw:recordData>
    </srw:record>
    <srw:record>
      <srw:recordSchema>info:srw/schema/1/dc-v1.1</srw:recordSchema>
      <srw:recordData>
        <dc:date>1953/07/18 00:00:00</dc:date>
        <dc:identifier>http://resolver.kb.nl/resolve?urn=anp:1953:07:18:68:mpeg21</dc:identifier>
        <dc:title>ANP Nieuwsbericht - 18-07-1953 - 68</dc:title>
      </srw:recordData>
    </srw:record>
  </srw:records>
</srw:searchRetrieveResponse>
"""

SRU_DIAGNOSTIC_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<srw:searchRetrieveResponse xmlns:srw="http://www.loc.gov/zing/srw/"
    xmlns:diag="http://www.loc.gov/zing/srw/diagnostic/">
  <srw:version>1.1</srw:version>
  <srw:numberOfRecords>0</srw:numberOfRecords>
  <srw:diagnostics>
    <diag:diagnostic>
      <diag:uri>info:srw/diagnostic/1/1</diag:uri>
      <diag:details>Collection DTS does not exist.</diag:details>
      <diag:message>General system error</diag:message>
    </diag:diagnostic>
  </srw:diagnostics>
</srw:searchRetrieveResponse>
"""


def test_parse_sru_collapses_envelope_to_the_engine_payload():
    """The SRU envelope arrives as {numberOfRecords, records} so results_path still works."""
    payload = search_module._parse_sru(SRU_RESPONSE)
    assert payload["numberOfRecords"] == 2
    assert len(payload["records"]) == 2
    first = payload["records"][0]
    assert first["title"] == "ANP Nieuwsbericht - 10-04-1966 - 15"
    assert first["identifier"].startswith("http://resolver.kb.nl/resolve?urn=anp:1966")
    assert first["date"].startswith("1966/04/10")
    # Dublin Core allows repeated elements; the second creator must survive as a list.
    assert first["creator"] == ["Waugh, William", "Smith, John"]


def test_parse_sru_raises_when_a_diagnostic_replaces_records():
    """A dead collection answers HTTP 200 with a diagnostic; it must not read as 'no matches'."""
    with pytest.raises(ValueError, match="Collection DTS does not exist"):
        search_module._parse_sru(SRU_DIAGNOSTIC_RESPONSE)


def test_parse_sru_raises_on_malformed_xml():
    """A non-XML response must not parse silently into an empty result set."""
    with pytest.raises(ValueError, match="not well-formed XML"):
        search_module._parse_sru("<not xml at all")


def test_parse_sru_treats_missing_total_as_zero():
    """A response without numberOfRecords reads as zero, not as a crash."""
    payload = search_module._parse_sru(
        '<?xml version="1.0"?>'
        '<srw:searchRetrieveResponse xmlns:srw="http://www.loc.gov/zing/srw/">'
        "<srw:records/>"
        "</srw:searchRetrieveResponse>"
    )
    assert payload["numberOfRecords"] == 0
    assert payload["records"] == []


def test_ingest_person_sru_emits_name_leads(tmp_path, monkeypatch):
    """The Delpher manifest drives the generic engine end to end, without a bespoke module."""
    path = tmp_path / "delpher.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        person_id = search_module._hash("person", "test", "@I1@")
        conn.execute(
            'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
            "VALUES (?, ?, ?, ?, ?)",
            [person_id, "William Waugh", "M", "1775", "1852"],
        )

        seen: list[str] = []

        def fake_fetch(url, headers, timeout, retries):
            seen.append(url)
            return SRU_RESPONSE

        monkeypatch.setattr(search_module, "_fetch_body", fake_fetch)
        manifest_path = (
            Path(__file__).parent.parent / "sources" / "nl" / "newspapers" / "delpher.yaml"
        )
        result = search_module.ingest_person(conn, person_id, manifest_path)

        # The request carries the name and the manifest's row cap, not placeholders.
        assert seen, "the engine made no request"
        assert "query=William+Waugh" in seen[0]
        assert "maximumRecords=20" in seen[0]
        # No post_filter on this manifest: every returned record is a lead to review.
        assert len(result.records) == 2
        assert all(record["record_kind"] == "newspaper_page" for record in result.records)
        assert all(assertion["predicate"] == "name_lead" for assertion in result.assertions)
        # The identifier is the clickable citation.
        assert result.records[0]["record_url"].startswith("http://resolver.kb.nl/resolve?urn=anp")
    finally:
        conn.close()


def test_preview_records_projects_the_declared_fields(ia_manifest):
    """A preview reads the manifest's own results_path and fields, and writes nothing."""

    def fake_fetch(url, headers, timeout, retries):
        return json.dumps(IA_RESPONSE)

    result = search_module.preview_records(ia_manifest, "William Waugh", fetch=fake_fetch)
    assert result["total"] == 2
    assert len(result["rows"]) == 2
    assert result["rows"][0]["title"] == "History of William Waugh"
    assert result["rows"][0]["record_key"] == "book1"


def test_preview_records_refuses_a_manifest_without_a_search_block():
    """There is nothing generic to ask, so it says so rather than fetching the wrong thing."""
    with pytest.raises(ValueError, match="no search: block"):
        search_module.preview_records({}, "anyone")


def test_preview_records_refuses_an_envelope_reporting_matches_without_them(ia_manifest):
    """A wrong results_path shows as the manifest's error, not as an empty collection."""
    empty = json.dumps({"response": {"numFound": 2, "docs": []}})

    def fake_fetch(url, headers, timeout, retries):
        return empty

    with pytest.raises(ValueError, match="reports 2 match"):
        search_module.preview_records(ia_manifest, "William Waugh", fetch=fake_fetch)


def test_preview_records_refuses_a_form_manifest():
    """FreeBMD is read through a form, not a URL, so the generic preview must refuse it."""
    manifest = search_module.load_manifest(
        Path(__file__).parent.parent / "sources" / "uk" / "vital-records" / "freebmd.yaml"
    )
    with pytest.raises(ValueError, match="no url"):
        search_module.preview_records(manifest, "William Waugh")
