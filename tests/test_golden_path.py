"""The golden path: a GEDCOM goes in, a cited answer comes out.

This is the test the plan calls "ties 1.4 → 1.5 together". It runs the real stack — schema, ingestion,
query — against a file on disk rather than an in-memory database, because the failure this is meant to
catch is provenance being dropped somewhere between the parser and the printed answer.

It fails if a claim reaches the report without a source pointer, which is the one property the whole
product rests on.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from genealogy.ingest import ingest_file, insert
from genealogy.query import person_report
from genealogy.schema import ddl

FIXTURE = Path(__file__).parent / "fixtures" / "sample.ged"
SOURCE = "golden-path"


@pytest.fixture()
def database(tmp_path):
    path = tmp_path / "golden.duckdb"
    conn = duckdb.connect(str(path))
    conn.execute(ddl())
    insert(conn, ingest_file(FIXTURE, SOURCE), SOURCE)
    conn.close()
    return path


def _person_with_custom_event(path: Path) -> str:
    conn = duckdb.connect(str(path))
    try:
        row = conn.execute(
            "SELECT subject_id FROM assertion WHERE predicate = 'has_event' "
            "AND object_id IN (SELECT event_id FROM event WHERE type LIKE 'Enslavement%')"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None, "the custom event did not survive ingestion"
    return row[0]


def _report(path: Path, person_id: str) -> str:
    conn = duckdb.connect(str(path))
    try:
        report = person_report(conn, person_id)
    finally:
        conn.close()
    assert report is not None
    return report


def test_ingest_then_query_returns_a_cited_answer(database):
    person_id = _person_with_custom_event(database)
    report = _report(database, person_id)
    assert "Enslavement Article for Runaway/Fugitive" in report
    assert "21 MAR 1820" in report
    assert "Alexandria" in report
    assert SOURCE in report
    assert "@I1@ INDI" in report


def test_every_claim_printed_carries_its_source(database):
    """The provenance contract: no claim without a pointer back to the record."""
    person_id = _person_with_custom_event(database)
    lines = _report(database, person_id).splitlines()
    claim_indices = [
        i for i, line in enumerate(lines)
        if line.startswith("  ") and not line.startswith("      ")
    ]
    assert claim_indices, "no claims in the report"
    for i in claim_indices:
        assert i + 1 < len(lines), "a claim was printed with no source line under it"
        assert lines[i + 1].strip().startswith("source "), f"claim without source: {lines[i]!r}"


def test_the_answer_survives_a_fresh_connection(database):
    """A rebuilt connection must give the same answer — nothing held in memory."""
    first = _report(database, _person_with_custom_event(database))
    second = _report(database, _person_with_custom_event(database))
    assert first == second


def test_person_id_is_stable_across_reingest(tmp_path):
    """Re-running the import must produce the same id, or citations would break on rebuild."""
    ids = []
    for name in ("a.duckdb", "b.duckdb"):
        path = tmp_path / name
        conn = duckdb.connect(str(path))
        conn.execute(ddl())
        insert(conn, ingest_file(FIXTURE, SOURCE), SOURCE)
        conn.close()
        ids.append(_person_with_custom_event(path))
    assert ids[0] == ids[1]
