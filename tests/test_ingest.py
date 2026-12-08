"""GEDCOM -> canonical rows: the assertion-per-fact rule and the custom-event trap."""

from __future__ import annotations

from pathlib import Path

import duckdb

from genealogy.ingest import ingest_file, insert
from genealogy.schema import ddl

FIXTURE = Path(__file__).parent / "fixtures" / "sample.ged"
SOURCE = "test-fixture"


def test_every_individual_becomes_a_person():
    result = ingest_file(FIXTURE, SOURCE)
    assert len(result.people) == 2
    names = {p["canonical_name"] for p in result.people}
    assert names == {"John Doe", "Jane Doe"}


def test_canonical_name_drops_gedcom_surname_slashes():
    """The display name is readable; the raw slashed form survives as the evidence."""
    result = ingest_file(FIXTURE, SOURCE)
    for person in result.people:
        assert "/" not in person["canonical_name"]
    raw_names = {n["name"] for n in result.names}
    assert raw_names == {"John /Doe/", "Jane /Doe/"}


def test_name_parts_are_parsed():
    result = ingest_file(FIXTURE, SOURCE)
    john = next(n for n in result.names if n["given"] == "John")
    assert john["surname"] == "Doe"
    assert john["source_id"] == SOURCE


def test_custom_even_type_survives_ingestion():
    """The single most important regression: a newspaper-bearing custom event must not vanish."""
    result = ingest_file(FIXTURE, SOURCE)
    types = [e["type"] for e in result.events]
    assert "Enslavement Article for Runaway/Fugitive" in types
    custom = next(e for e in result.events if e["type"].startswith("Enslavement"))
    assert custom["date_start"] == "1820-03-21"
    assert custom["date_precision"] == "day"
    assert custom["place_id"] is not None


def test_known_tags_map_to_readable_types():
    result = ingest_file(FIXTURE, SOURCE)
    types = {e["type"] for e in result.events}
    assert {"Birth", "Death"} <= types


def test_place_rows_are_deduplicated():
    result = ingest_file(FIXTURE, SOURCE)
    names = [p["name"] for p in result.places]
    assert len(names) == len(set(names))


def test_every_fact_has_an_assertion_pointing_at_its_record():
    """The pointer must resolve to a row, not just be a readable string."""
    result = ingest_file(FIXTURE, SOURCE)
    assert result.assertions, "no assertions produced"
    by_id = {r["source_record_id"]: r for r in result.source_records}
    for assertion in result.assertions:
        assert assertion["source_id"] == SOURCE
        record = by_id[assertion["source_record_id"]]
        assert record["source_id"] == SOURCE
        assert record["record_kind"] in ("gedcom_individual", "gedcom_family")
        assert record["record_url"] is None
        assert assertion["method"] == "gedcom_import"
        assert assertion["confidence"] == "asserted"
        assert assertion["assertion_id"]


def test_family_blocks_become_source_records_too():
    """FAM blocks get rows, which the relationship assertions point at."""
    result = ingest_file(FIXTURE, SOURCE)
    families = [r for r in result.source_records if r["record_kind"] == "gedcom_family"]
    assert families, "FAM blocks were dropped"
    for family in families:
        assert family["record_key"].startswith("@F")
        assert family["record_text"].startswith("0 ")
        assert "INDI" not in family["record_kind"]


def test_source_record_text_keeps_the_whole_block():
    result = ingest_file(FIXTURE, SOURCE)
    john = next(r for r in result.source_records if "John /Doe/" in r["record_text"])
    lines = john["record_text"].split("\n")
    # The whole block, from its own pointer down to its last child - not just the
    # top line. A pointer that resolves to one line would lose the evidence.
    assert lines[0].startswith("0 @")
    assert "1 NAME John /Doe/" in lines
    assert len(lines) > 5


def test_ids_are_stable_across_runs():
    first = ingest_file(FIXTURE, SOURCE)
    second = ingest_file(FIXTURE, SOURCE)
    assert [p["person_id"] for p in first.people] == [p["person_id"] for p in second.people]
    assert {a["assertion_id"] for a in first.assertions} == {
        a["assertion_id"] for a in second.assertions
    }


def test_gedcom_dates_are_parsed_with_precision():
    """The ingest normalises the form the parser knows and flags how complete it was."""
    result = ingest_file(FIXTURE, SOURCE)
    starts = {e["date_start"] for e in result.events}
    assert {"1900-01-01", "1970-02-02", "1820-03-21", "1905"} <= starts
    assert (
        next(e for e in result.events if e["date_start"] == "1900-01-01")["date_precision"] == "day"
    )
    assert next(e for e in result.events if e["date_start"] == "1905")["date_precision"] == "about"


def test_reingesting_leaves_parsed_dates_stable():
    """A second insert must not move a parsed value, or a rebuild would change claims."""
    conn = duckdb.connect(":memory:")
    try:
        conn.execute(ddl())
        insert(conn, ingest_file(FIXTURE, SOURCE), SOURCE)
        first = conn.execute(
            "SELECT event_id, date_start, date_end, date_precision FROM event ORDER BY event_id"
        ).fetchall()
        insert(conn, ingest_file(FIXTURE, SOURCE), SOURCE)
        second = conn.execute(
            "SELECT event_id, date_start, date_end, date_precision FROM event ORDER BY event_id"
        ).fetchall()
    finally:
        conn.close()
    assert first == second
    assert {row[3] for row in first} == {"day", "about"}


def test_unparseable_date_is_preserved_raw_and_flagged(tmp_path):
    """An unsupported DATE reaches the event row raw, flagged, and is reported."""
    gedcom = tmp_path / "odd-date.ged"
    gedcom.write_text(
        "0 HEAD\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME Odd /Date/\n"
        "1 BIRT\n2 DATE Aft. Oct 1896\n0 TRLR\n",
        encoding="utf-8",
    )
    result = ingest_file(gedcom, "odd-date")
    event = result.events[0]
    assert event["date_start"] == "Aft. Oct 1896"
    assert event["date_end"] is None
    assert event["date_precision"] == "unparsed"
    assert result.unparsed_dates == [{"event_id": event["event_id"], "value": "Aft. Oct 1896"}]


def test_rows_insert_into_the_canonical_schema():
    result = ingest_file(FIXTURE, SOURCE)
    conn = duckdb.connect(":memory:")
    try:
        conn.execute(ddl())
        insert(conn, result, SOURCE)
        people = conn.execute('SELECT count(*) FROM "person"').fetchone()[0]
        assertions = conn.execute('SELECT count(*) FROM "assertion"').fetchone()[0]
        # the custom event is queryable after insertion
        custom = conn.execute(
            "SELECT type, date_start FROM \"event\" WHERE type LIKE 'Enslavement%'"
        ).fetchone()
    finally:
        conn.close()
    assert people == 2
    assert assertions == len(result.assertions)
    assert custom == ("Enslavement Article for Runaway/Fugitive", "1820-03-21")


def test_families_do_not_become_people():
    result = ingest_file(FIXTURE, SOURCE)
    assert all(p["canonical_name"] != "@F1@" for p in result.people)


CITATION_FIXTURE = Path(__file__).parent / "fixtures" / "citations.ged"


def test_sour_blocks_become_source_records():
    """A level-0 SOUR block is a unit of evidence and gets its own row."""
    result = ingest_file(CITATION_FIXTURE, "citations-fixture")
    sources = [s for s in result.source_records if s["record_kind"] == "gedcom_source"]
    titles = {s["title"] for s in sources}
    assert titles == {"1850 United States Federal Census", "Waugh Family Bible"}
    # a block inside a local file has no address to click
    assert all(s["record_url"] is None for s in sources)


def test_citation_links_assertion_to_source_block():
    """The citation edge carries the pointer, page, quality and quoted text."""
    result = ingest_file(CITATION_FIXTURE, "citations-fixture")
    assert len(result.citations) == 2
    by_page = {c["page"]: c for c in result.citations}
    census = by_page["Roll 123, page 45, dwelling 12"]
    assert census["quality"] == "3"
    bible = next(c for c in result.citations if c["page"] is None)
    assert "eighteen hundred and twenty" in bible["text"]
    # every citation resolves to a source_record row and an assertion row
    source_ids = {s["source_record_id"] for s in result.source_records}
    assertion_ids = {a["assertion_id"] for a in result.assertions}
    for citation in result.citations:
        assert citation["source_record_id"] in source_ids
        assert citation["assertion_id"] in assertion_ids


def test_citations_insert_into_the_canonical_schema():
    result = ingest_file(CITATION_FIXTURE, "citations-fixture")
    conn = duckdb.connect(":memory:")
    try:
        conn.execute(ddl())
        insert(conn, result, "citations-fixture")
        rows = conn.execute('SELECT count(*) FROM "citation"').fetchone()[0]
        joined = conn.execute(
            'SELECT count(*) FROM "citation" c '
            'JOIN "source_record" s ON s.source_record_id = c.source_record_id '
            'JOIN "assertion" a ON a.assertion_id = c.assertion_id'
        ).fetchone()[0]
    finally:
        conn.close()
    assert rows == 2
    assert joined == 2


FAMILY = Path(__file__).parent / "fixtures" / "family.ged"


def test_fam_records_become_relationships_traced_to_their_fam():
    """Edges match the file's own HUSB/WIFE/CHIL totals, and each cites its FAM block."""
    result = ingest_file(FAMILY, SOURCE)
    # F1: 1 spouse pair (2 directions) + 2 children x 2 parents; F2: no resolvable child or husband.
    assert len(result.relationships) == 2 + 2 * 2
    predicates = sorted(r["predicate"] for r in result.relationships)
    assert predicates == ["father"] * 2 + ["mother"] * 2 + ["spouse"] * 2
    by_id = {r["source_record_id"]: r for r in result.source_records}
    edge_assertions = [
        a for a in result.assertions if a["predicate"] in ("father", "mother", "spouse")
    ]
    assert len(edge_assertions) == len(result.relationships)
    for assertion in edge_assertions:
        assert by_id[assertion["source_record_id"]]["record_key"] == "@F1@"


def test_dangling_pointer_is_reported_not_linked():
    result = ingest_file(FAMILY, SOURCE)
    assert [s["reason"] for s in result.skipped] == ["CHIL points at unknown @I9@"]


def test_discarded_level0_records_are_counted():
    result = ingest_file(FAMILY, SOURCE)
    assert result.skipped_records == {"HEAD": 1, "SUBM": 1, "TRLR": 1}


def test_relationships_insert_idempotently():
    result = ingest_file(FAMILY, SOURCE)
    conn = duckdb.connect(":memory:")
    conn.execute(ddl())
    insert(conn, result, SOURCE)
    insert(conn, result, SOURCE)
    assert conn.execute("SELECT count(*) FROM relationship").fetchone()[0] == 6
