"""Place identity: identifiers, links, and the decide-only path from candidate to link.

Everything here runs offline against a real DuckDB with the generated DDL, because the
rules under test are the join between the schema and the code: the primary key is what
makes re-attaching an identifier a no-op, and `ON CONFLICT DO NOTHING` only has
something to conflict with once that key exists.

The one behaviour worth more than the rest: **a candidate is never a link.** A proposal
writes a `place_candidate` and nothing else; only a decision does, and accepting without
naming who asserts it is refused.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from genealogy import places
from genealogy.ingest import IngestResult, insert
from genealogy.schema import ddl

WILKESBORO = "place-wilkesboro"
TEXT_ROW = "place-text-row"

OHM_SCHEME = "openhistoricalmap"
OHM_VALUE = "node/2124708242"


@pytest.fixture()
def db(tmp_path):
    conn = duckdb.connect(str(tmp_path / "places.duckdb"))
    conn.execute(ddl())
    # Two rows for one place, which is the situation the whole module exists for: one
    # from a gazetteer with coordinates, one from a record's place text without.
    conn.execute(
        "INSERT INTO place (place_id, name, latitude, longitude, valid_from, valid_to) "
        "VALUES (?, 'Wilkesboro', 36.1485415, -81.1518132, '1778', NULL)",
        [WILKESBORO],
    )
    conn.execute(
        "INSERT INTO place (place_id, name, valid_from, valid_to) VALUES (?, ?, '', '')",
        [TEXT_ROW, "Wilkesboro, Wilkes County, North Carolina"],
    )
    try:
        yield conn
    finally:
        conn.close()


def _db_file(tmp_path) -> Path:
    """The same two-row fixture, on disk, because the CLI opens a path rather than a connection."""
    path = tmp_path / "places-cli.duckdb"
    with duckdb.connect(str(path)) as conn:
        conn.execute(ddl())
        conn.execute(
            "INSERT INTO place (place_id, name, latitude, longitude, valid_from, valid_to) "
            "VALUES (?, 'Wilkesboro', 36.1485415, -81.1518132, '1778', NULL)",
            [WILKESBORO],
        )
        conn.execute(
            "INSERT INTO place (place_id, name, valid_from, valid_to) VALUES (?, ?, '', '')",
            [TEXT_ROW, "Wilkesboro, Wilkes County, North Carolina"],
        )
    return path


def test_the_three_tables_are_in_the_schema_with_primary_keys():
    """A table with no key makes a re-run duplicate its rows instead of no-op."""
    from genealogy.models import TABLES
    from genealogy.schema import PRIMARY_KEYS

    names = {name for name, _model in TABLES}
    assert {"place_identifier", "place_link", "place_candidate"} <= names
    assert set(PRIMARY_KEYS) >= {"place_identifier", "place_link", "place_candidate"}


def test_attaching_an_identifier_round_trips(db):
    places.attach_identifier(db, WILKESBORO, OHM_SCHEME, OHM_VALUE, OHM_SCHEME)

    assert places.identifiers_for(db, WILKESBORO) == [(OHM_SCHEME, OHM_VALUE, OHM_SCHEME)]


def test_attaching_the_same_identifier_twice_is_a_no_op(db):
    places.attach_identifier(db, WILKESBORO, OHM_SCHEME, OHM_VALUE, OHM_SCHEME)
    places.attach_identifier(db, WILKESBORO, OHM_SCHEME, OHM_VALUE, OHM_SCHEME)

    assert db.execute("SELECT count(*) FROM place_identifier").fetchone()[0] == 1


def test_a_second_source_asserting_the_same_identifier_does_not_add_a_row(db):
    """Pins the real behaviour, so nobody reads the PK and assumes both are kept.

    The write is idempotent on (place, scheme, value) - three columns - while the primary
    key is four, so the first source keeps the row and a later source asserting the very
    same identifier is dropped. Whether that is right is open (see the plan backlog); what
    the test fixes is that it is deliberate and visible rather than a silent surprise.
    """
    places.attach_identifier(db, WILKESBORO, OHM_SCHEME, OHM_VALUE, "openhistoricalmap")
    places.attach_identifier(db, WILKESBORO, OHM_SCHEME, OHM_VALUE, "manual_triage")

    assert places.identifiers_for(db, WILKESBORO) == [(OHM_SCHEME, OHM_VALUE, "openhistoricalmap")]


def test_an_identifier_for_an_unknown_place_is_refused(db):
    with pytest.raises(ValueError, match="no place with id"):
        places.attach_identifier(db, "nope", OHM_SCHEME, OHM_VALUE, OHM_SCHEME)


def test_an_empty_identifier_is_refused(db):
    """An identifier row that says nothing is worse than a missing one: it looks identified."""
    with pytest.raises(ValueError, match="scheme and a value"):
        places.attach_identifier(db, WILKESBORO, "", "", OHM_SCHEME)
    with pytest.raises(ValueError, match="scheme and a value"):
        places.attach_identifier(db, WILKESBORO, OHM_SCHEME, "", OHM_SCHEME)


def test_an_identifier_inserted_twice_through_ingest_is_a_no_op(db):
    """The adapter path, not just the helper: `insert()` twice must write one row."""
    result = IngestResult()
    result.place_identifiers.append(
        {
            "place_id": WILKESBORO,
            "scheme": OHM_SCHEME,
            "value": OHM_VALUE,
            "source_id": OHM_SCHEME,
            "created_at": "2026-10-30T00:00:00+00:00",
        }
    )
    insert(db, result, OHM_SCHEME)
    insert(db, result, OHM_SCHEME)

    assert db.execute("SELECT count(*) FROM place_identifier").fetchone()[0] == 1


def test_a_link_records_an_equivalence_and_is_symmetric(db):
    link_id = places.add_link(db, WILKESBORO, TEXT_ROW, "curator:josh")

    row = db.execute(
        "SELECT place_a_id, place_b_id, method, confidence, source_id FROM place_link "
        "WHERE link_id = ?",
        [link_id],
    ).fetchone()
    assert row is not None
    assert row[0] < row[1]
    assert row[2:] == ("manual_curated", "asserted", "curator:josh")
    # One link, readable from both sides: each end reports the other, and a caller on
    # either side sees the equivalence rather than a one-directional claim.
    assert places.links_for(db, WILKESBORO) == [(TEXT_ROW, "manual_curated", "asserted")]
    assert places.links_for(db, TEXT_ROW) == [(WILKESBORO, "manual_curated", "asserted")]


def test_a_link_is_idempotent_and_order_insensitive(db):
    first = places.add_link(db, WILKESBORO, TEXT_ROW, "curator:josh")
    second = places.add_link(db, TEXT_ROW, WILKESBORO, "curator:josh")

    assert first == second
    assert db.execute("SELECT count(*) FROM place_link").fetchone()[0] == 1


def test_a_place_cannot_be_linked_to_itself(db):
    with pytest.raises(ValueError, match="itself"):
        places.add_link(db, WILKESBORO, WILKESBORO, "curator:josh")


def test_a_link_to_an_unknown_place_is_refused(db):
    with pytest.raises(ValueError, match="no place with id"):
        places.add_link(db, WILKESBORO, "nope", "curator:josh")


def test_a_shared_identifier_is_proposed_not_linked(db):
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")

    proposed = places.propose_shared_identifier_candidates(db)

    assert len(proposed) == 1
    assert proposed[0]["score"] == 1.0
    assert proposed[0]["evidence"] == f"both carry {OHM_SCHEME} {OHM_VALUE}"
    # The proposal is a candidate: no link exists until a person decides.
    assert db.execute("SELECT count(*) FROM place_link").fetchone()[0] == 0
    assert places.links_for(db, WILKESBORO) == []
    pending = places.list_candidates(db, "pending")
    assert len(pending) == 1
    # Names are resolved for the reader; ids alone are not a decision anyone can make.
    # Which side is "left" follows the ordered pair, so compare as a set.
    assert {pending[0][2], pending[0][4]} == {
        "Wilkesboro",
        "Wilkesboro, Wilkes County, North Carolina",
    }


def test_two_places_without_a_shared_identifier_propose_nothing(db):
    places.attach_identifier(db, WILKESBORO, OHM_SCHEME, OHM_VALUE, OHM_SCHEME)

    assert places.propose_shared_identifier_candidates(db) == []


def test_proposing_twice_proposes_nothing_new(db):
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")
    places.propose_shared_identifier_candidates(db)

    assert places.propose_shared_identifier_candidates(db) == []
    assert db.execute("SELECT count(*) FROM place_candidate").fetchone()[0] == 1


def test_a_linked_pair_is_not_proposed_again(db):
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")
    places.add_link(db, WILKESBORO, TEXT_ROW, "curator:josh")

    assert places.propose_shared_identifier_candidates(db) == []


def test_accepting_writes_the_link_and_names_who_asserted_it(db):
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")
    candidate_id = places.propose_shared_identifier_candidates(db)[0]["candidate_id"]

    assert places.decide(db, candidate_id, "accepted", "joshmock") == "accepted"

    row = db.execute(
        "SELECT method, confidence, source_id, source_record_id FROM place_link"
    ).fetchone()
    assert row == ("accepted_exact_identifier", "asserted", "joshmock", "place_identifier_exact")
    assert places.list_candidates(db, "pending") == []
    assert places.list_candidates(db, "accepted")[0][0] == candidate_id


def test_accepting_without_a_source_is_refused(db):
    """A link is a human assertion, and every assertion here names who made it."""
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")
    candidate_id = places.propose_shared_identifier_candidates(db)[0]["candidate_id"]

    with pytest.raises(ValueError, match="source-id"):
        places.decide(db, candidate_id, "accepted")

    assert db.execute("SELECT count(*) FROM place_link").fetchone()[0] == 0
    assert db.execute("SELECT decision FROM place_candidate").fetchone()[0] == "pending"


def test_a_rejection_keeps_the_row_and_is_never_re_proposed(db):
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")
    candidate_id = places.propose_shared_identifier_candidates(db)[0]["candidate_id"]

    places.decide(db, candidate_id, "rejected")

    assert db.execute("SELECT decision FROM place_candidate").fetchone()[0] == "rejected"
    assert db.execute("SELECT count(*) FROM place_link").fetchone()[0] == 0
    # Re-running the proposal must not resurrect a judgement a person already made.
    assert places.propose_shared_identifier_candidates(db) == []


def test_an_unknown_candidate_is_refused(db):
    with pytest.raises(ValueError, match="no place candidate with id"):
        places.decide(db, "nope", "accepted", "joshmock")


def test_an_unknown_decision_is_refused(db):
    with pytest.raises(ValueError, match="accepted or rejected"):
        places.decide(db, "nope", "maybe", "joshmock")


def test_the_place_command_lists_places_with_what_each_is_known_by(tmp_path, capsys):
    """The CLI is a thin wrapper, so a wrapper test is enough - but it is not nothing.

    It is what catches an argument wired to the wrong parameter, and it pins the one thing
    a reader of the output must not have to guess: the external id shown next to the name.
    """
    from genealogy.cli import place as place_cmd

    db_path = _db_file(tmp_path)
    with duckdb.connect(str(db_path)) as conn:
        places.attach_identifier(conn, WILKESBORO, OHM_SCHEME, OHM_VALUE, OHM_SCHEME)

    assert place_cmd(None, db_path) == 0
    listed = capsys.readouterr().out
    assert "Wilkesboro" in listed
    assert f"{OHM_SCHEME}:{OHM_VALUE}" in listed

    assert place_cmd(WILKESBORO, db_path) == 0
    detail = capsys.readouterr().out
    assert "known as:" in detail
    assert f"{OHM_SCHEME}:{OHM_VALUE}" in detail


def test_the_place_command_reports_an_unknown_id_without_a_traceback(tmp_path, capsys):
    from genealogy.cli import place as place_cmd

    assert place_cmd("nope", _db_file(tmp_path)) == 1
    assert "no place with id nope" in capsys.readouterr().err


def test_the_place_candidates_command_proposes_and_then_decides(tmp_path, capsys):
    """The whole flow through the CLI, which is how a person actually meets it."""
    from genealogy.cli import decide_place as decide_place_cmd
    from genealogy.cli import place_candidates as place_candidates_cmd

    db_path = _db_file(tmp_path)
    with duckdb.connect(str(db_path)) as conn:
        for pid in (WILKESBORO, TEXT_ROW):
            places.attach_identifier(conn, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")

    assert place_candidates_cmd(True, "pending", db_path) == 0
    proposed = capsys.readouterr().out
    assert "proposed 1 new candidate(s)" in proposed
    assert f"both carry {OHM_SCHEME} {OHM_VALUE}" in proposed
    # Read the id back from the database rather than parsing it out of the prose: a test
    # that breaks when the wording of a status line changes is testing the wrong thing.
    with duckdb.connect(str(db_path)) as conn:
        candidate_id = conn.execute("SELECT candidate_id FROM place_candidate").fetchone()[0]

    # Accepting without a source is refused through the CLI too, and says why.
    assert decide_place_cmd(candidate_id, "accepted", None, db_path) == 1
    assert "--source-id" in capsys.readouterr().err

    assert decide_place_cmd(candidate_id, "accepted", "joshmock", db_path) == 0
    assert "now linked" in capsys.readouterr().out
    with duckdb.connect(str(db_path)) as conn:
        assert conn.execute("SELECT count(*) FROM place_link").fetchone()[0] == 1


def test_the_fixture_database_is_the_shape_the_tests_assume(db):
    """Guard against the fixture drifting into a state the assertions cannot detect."""
    assert Path("tests/fixtures/sample.ged").exists()
    assert db.execute("SELECT count(*) FROM place").fetchone()[0] == 2
