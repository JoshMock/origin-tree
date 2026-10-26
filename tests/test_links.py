"""Curated person links: the mechanism that lets a second dataset attach to a person.

The derived-entity decision means ``Person`` has no ``source_id``. The payoff only
arrives when two datasets can describe the same individual — which needs an
explicit statement that two ids are one person. These tests pin the properties
that make the link table safe: symmetric storage, idempotent writes, refusal to
link nonsense, and a report that shows where the extra evidence sits.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from genealogy.ingest import ingest_file, insert
from genealogy.links import add_link, links_for
from genealogy.query import person_report
from genealogy.schema import ddl

FIXTURE = Path(__file__).parent / "fixtures" / "sample.ged"
SOURCE = "link-test"


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "links.duckdb"
    conn = duckdb.connect(str(path))
    conn.execute(ddl())
    insert(conn, ingest_file(FIXTURE, SOURCE), SOURCE)
    try:
        yield conn
    finally:
        conn.close()


def _two_people(conn) -> tuple[str, str]:
    rows = conn.execute("SELECT person_id FROM person ORDER BY person_id LIMIT 2").fetchall()
    assert len(rows) == 2, "fixture needs at least two people"
    return rows[0][0], rows[1][0]


def test_add_link_records_an_equivalence(db):
    a, b = _two_people(db)
    link_id = add_link(db, a, b, "curator:josh")
    row = db.execute(
        "SELECT person_a_id, person_b_id, method, confidence, source_id "
        "FROM person_link WHERE link_id = ?",
        [link_id],
    ).fetchone()
    assert row is not None
    # Ascending order regardless of call order, so the pair is symmetric by construction.
    assert row[0] < row[1]
    assert row[2:] == ("manual_curated", "asserted", "curator:josh")


def test_link_is_idempotent_and_order_insensitive(db):
    a, b = _two_people(db)
    first = add_link(db, a, b, "curator:josh")
    second = add_link(db, b, a, "curator:josh")
    assert first == second
    count = db.execute("SELECT count(*) FROM person_link").fetchone()[0]
    assert count == 1


def test_self_link_is_refused(db):
    a, _ = _two_people(db)
    with pytest.raises(ValueError, match="themselves"):
        add_link(db, a, a, "curator:josh")


def test_unknown_person_is_refused(db):
    a, _ = _two_people(db)
    with pytest.raises(ValueError, match="no person with id"):
        add_link(db, a, "does-not-exist", "curator:josh")


def test_links_for_finds_the_pair_from_either_side(db):
    a, b = _two_people(db)
    add_link(db, a, b, "curator:josh")
    assert links_for(db, a)[0][0] == b
    assert links_for(db, b)[0][0] == a
    assert links_for(db, "nobody") == []


def test_report_shows_the_linked_individual_and_its_evidence(db):
    """The whole point: the report must say another id describes the same person."""
    a, b = _two_people(db)
    add_link(db, a, b, "curator:josh")
    report = person_report(db, a)
    assert report is not None
    assert "Same individual as" in report
    assert b in report
    assert "source curator:josh [person_link]" in report


def test_link_survives_a_fresh_connection(db, tmp_path):
    """A link is a row, not in-memory state — reopening the file must keep it."""
    a, b = _two_people(db)
    link_id = add_link(db, a, b, "curator:josh")
    db.close()
    conn = duckdb.connect(str(tmp_path / "links.duckdb"))
    try:
        kept = conn.execute(
            "SELECT count(*) FROM person_link WHERE link_id = ?", [link_id]
        ).fetchone()[0]
    finally:
        conn.close()
    assert kept == 1
