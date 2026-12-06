"""The person query: every claim resolves to readable text with its source intact."""

from __future__ import annotations

import re
from pathlib import Path

import duckdb
import pytest

from genealogy.ingest import ingest_file, insert
from genealogy.query import list_people, person_report
from genealogy.schema import ddl

FIXTURE = Path(__file__).parent / "fixtures" / "sample.ged"
SOURCE = "test-fixture"


@pytest.fixture()
def conn():
    connection = duckdb.connect(":memory:")
    connection.execute(ddl())
    insert(connection, ingest_file(FIXTURE, SOURCE), SOURCE)
    yield connection
    connection.close()


def _john(conn) -> str:
    return next(pid for pid, name, *_ in list_people(conn) if "John" in name)


def test_list_people_returns_everyone(conn):
    people = list_people(conn)
    assert len(people) == 2
    assert all(row[0] for row in people)


def test_person_report_shows_the_name_and_id(conn):
    report = person_report(conn, _john(conn))
    assert "John /Doe/" in report
    assert "person_id" in report


def test_every_claim_shows_its_source_and_record(conn):
    report = person_report(conn, _john(conn))
    claim_lines = [line for line in report.splitlines() if line.strip().startswith("source ")]
    assert claim_lines, "no source lines in the report"
    for line in claim_lines:
        assert SOURCE in line
        # A fact cites its INDI block; a family edge cites the FAM block it came from.
        assert re.search(r"@[A-Z]\d+@", line)
        assert "asserted" in line


def test_events_are_resolved_to_type_date_place(conn):
    report = person_report(conn, _john(conn))
    assert "Birth" in report
    assert "1 JAN 1900" in report
    assert "Colchester" in report


def test_custom_event_is_visible_in_the_report(conn):
    """The newspaper event is the reason the demo exists; it must show up in the answer."""
    report = person_report(conn, _john(conn))
    assert "Enslavement Article for Runaway/Fugitive" in report
    assert "21 MAR 1820" in report


def test_unknown_id_returns_none(conn):
    assert person_report(conn, "does-not-exist") is None


def test_report_states_how_many_claims_and_sources(conn):
    report = person_report(conn, _john(conn))
    assert "claims from" in report
