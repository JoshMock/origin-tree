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


@pytest.fixture()
def empty_db(tmp_path):
    """A database with the real DDL and no rows.

    The scored path is pairwise over every place, so a test for it has to start from a
    known-empty table: run against the two-row fixture above, every new row would also be
    scored against the gazetteer row and the assertions would be about the fixture instead
    of about the rule.
    """
    conn = duckdb.connect(str(tmp_path / "places-empty.duckdb"))
    conn.execute(ddl())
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


#: The shipped recipes, addressed from the test file rather than from the working
#: directory, so `pytest` run from anywhere reads the same files the CLI reads.
RECIPE_DIR = Path(__file__).resolve().parents[1] / "joins" / "place"
EXACT_RECIPE = RECIPE_DIR / "exact_identifier.yaml"
SCORED_RECIPE = RECIPE_DIR / "scored.yaml"


def _propose_exact(conn) -> list[dict]:
    return places.resolve(conn, EXACT_RECIPE)


def _propose_scored(conn) -> list[dict]:
    return places.resolve(conn, SCORED_RECIPE)


def _place(conn, place_id, name, *, valid_from="", valid_to="", lat=None, lon=None):
    """One place row, written the way an adapter would write it."""
    conn.execute(
        "INSERT INTO place (place_id, name, latitude, longitude, valid_from, valid_to) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [place_id, name, lat, lon, valid_from, valid_to],
    )
    return place_id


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

    proposed = _propose_exact(db)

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

    assert _propose_exact(db) == []


def test_proposing_twice_proposes_nothing_new(db):
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")
    _propose_exact(db)

    assert _propose_exact(db) == []
    assert db.execute("SELECT count(*) FROM place_candidate").fetchone()[0] == 1


def test_a_linked_pair_is_not_proposed_again(db):
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")
    places.add_link(db, WILKESBORO, TEXT_ROW, "curator:josh")

    assert _propose_exact(db) == []


def test_accepting_writes_the_link_and_names_who_asserted_it(db):
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")
    candidate_id = _propose_exact(db)[0]["candidate_id"]

    assert places.decide(db, candidate_id, "accepted", "joshmock") == "accepted"

    row = db.execute(
        "SELECT method, confidence, source_id, source_record_id FROM place_link"
    ).fetchone()
    assert row == ("accepted_exact_identifier", "asserted", "joshmock", "place-exact-identifier")
    assert places.list_candidates(db, "pending") == []
    assert places.list_candidates(db, "accepted")[0][0] == candidate_id


def test_accepting_without_a_source_is_refused(db):
    """A link is a human assertion, and every assertion here names who made it."""
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")
    candidate_id = _propose_exact(db)[0]["candidate_id"]

    with pytest.raises(ValueError, match="source-id"):
        places.decide(db, candidate_id, "accepted")

    assert db.execute("SELECT count(*) FROM place_link").fetchone()[0] == 0
    assert db.execute("SELECT decision FROM place_candidate").fetchone()[0] == "pending"


def test_a_rejection_keeps_the_row_and_is_never_re_proposed(db):
    for pid in (WILKESBORO, TEXT_ROW):
        places.attach_identifier(db, pid, OHM_SCHEME, OHM_VALUE, "manual_triage")
    candidate_id = _propose_exact(db)[0]["candidate_id"]

    places.decide(db, candidate_id, "rejected")

    assert db.execute("SELECT decision FROM place_candidate").fetchone()[0] == "rejected"
    assert db.execute("SELECT count(*) FROM place_link").fetchone()[0] == 0
    # Re-running the proposal must not resurrect a judgement a person already made.
    assert _propose_exact(db) == []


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


# The scored path (task 2.23, Josh's decision D7).
#
# Two of these tests record what the reused person gate CANNOT do, and one of them pins a
# known false positive. Those matter more than they look: a suite that only asserted the
# happy path would let the measured limitations in joins/place/scored.yaml become claims
# nobody checks, which is how a threshold quietly stops meaning what its comment says.


def test_the_place_numbers_are_the_person_numbers_by_decision():
    """Josh, D7: "start with using the same as person rules, we can adjust later."

    The numbers are repeated in places.py rather than imported, so that tuning one side is a
    visible act - and this test is what makes the repetition safe. If either side is tuned,
    it fails here rather than quietly answering differently for the same idea.
    """
    from genealogy import identity

    assert places.DEFAULT_WEIGHTS == identity._DEFAULT_WEIGHTS
    assert places.DEFAULT_EMIT == identity._DEFAULT_EMIT
    assert (
        places.DEFAULT_THRESHOLDS["name_similarity"]
        == identity._DEFAULT_THRESHOLDS["name_similarity"]
    )
    # The date and distance thresholds are the same numbers measuring the same tolerance;
    # they are named differently because a place has a validity window where a person has a
    # birth date, and coordinates of its own where a person has a birth place.
    assert (
        places.DEFAULT_THRESHOLDS["valid_window_years"]
        == identity._DEFAULT_THRESHOLDS["birth_date_years"]
    )
    assert (
        places.DEFAULT_THRESHOLDS["coordinate_km"] == identity._DEFAULT_THRESHOLDS["birth_place_km"]
    )


def test_the_shipped_scored_recipe_declares_the_numbers_the_code_uses():
    """The recipe is the artefact a human tunes; the code mirrors it, so they must agree."""
    import yaml

    recipe = yaml.safe_load(SCORED_RECIPE.read_text(encoding="utf-8"))

    assert recipe["strategy"] == "scored"
    assert recipe["output"] == "candidate"
    assert recipe["weights"] == places.DEFAULT_WEIGHTS
    assert recipe["thresholds"] == places.DEFAULT_THRESHOLDS
    assert recipe["emit_threshold"] == places.DEFAULT_EMIT


def test_the_shipped_exact_recipe_declares_only_globally_unique_schemes():
    import yaml

    recipe = yaml.safe_load(EXACT_RECIPE.read_text(encoding="utf-8"))

    assert recipe["strategy"] == "exact_identifier"
    assert recipe["output"] == "candidate"
    assert set(recipe["schemes"]) == {"wikidata", "openhistoricalmap"}


def test_a_near_identical_name_with_a_compatible_window_is_proposed(empty_db):
    """The rule doing its job: a spelling variant of one name, same period."""
    _place(empty_db, "wilkesboro-a", "Wilkesboro", valid_from="1778")
    _place(empty_db, "wilkesboro-b", "Wilkesborough", valid_from="1778")

    proposed = _propose_scored(empty_db)

    assert len(proposed) == 1
    assert proposed[0]["method"] == "scored"
    # 0.870 is the measured name ratio for this pair, and it clears the 0.85 gate the recipe
    # claims it clears. The score is the weighted average over the signals that were present
    # (name and date), renormalized - the coordinates are absent, so they are skipped rather
    # than counted against the pair.
    name_signal, date_signal = 0.869565, 1.0
    weights = places.DEFAULT_WEIGHTS
    assert proposed[0]["score"] == pytest.approx(
        (weights["name"] * name_signal + weights["date"] * date_signal)
        / (weights["name"] + weights["date"]),
        abs=1e-4,
    )
    assert "name_sim=0.870" in proposed[0]["evidence"]
    assert "window_gap=0y" in proposed[0]["evidence"]
    assert "skipped signals: place" in proposed[0]["evidence"]


def test_a_records_place_text_is_not_proposed_by_the_reused_name_gate(empty_db):
    """The measured limit of Josh's "same numbers for now" decision, pinned as a fact.

    A record's free-text place and a gazetteer entry name the same town, and the person gate
    cannot see it: the free text carries an administrative hierarchy a person's name never
    does. Not a bug to fix here - the fix is a place-specific name rule, which is a decision -
    but it IS the honest state of place matching, so it is asserted rather than left for
    someone to discover by wondering why the join is empty.
    """
    _place(empty_db, "gazetteer", "Wilkesboro", valid_from="1778")
    _place(empty_db, "record-text", "Wilkesboro, Wilkes County, North Carolina")

    assert _propose_scored(empty_db) == []
    assert empty_db.execute("SELECT count(*) FROM place_candidate").fetchone()[0] == 0


def test_a_directional_prefix_is_not_yet_enough_to_keep_two_towns_apart(empty_db):
    """A known false positive, pinned so it is a decision rather than a surprise.

    Measured on the demo database, not invented: the first candidate the shipped recipe
    proposes there is "Wilkesboro, Wilkes, North Carolina, USA" against "North Wilkesboro,
    Wilkes, North Carolina, USA" - two different towns, 0.923 on the name gate, proposed
    because those rows carry no dates or coordinates and the name signal is then renormalized
    to the full weight.

    This test asserts today's behaviour on purpose. It is the concrete case behind the tuning
    decision: whether a whole-string name ratio should ever be enough on its own, and whether
    a place name rule has to compare the leading component before the rest. When Josh sets
    those numbers this test changes with them, which is the point - deliberately, not by drift.
    """
    _place(empty_db, "wilkesboro", "Wilkesboro, Wilkes, North Carolina, USA")
    _place(empty_db, "north-wilkesboro", "North Wilkesboro, Wilkes, North Carolina, USA")

    proposed = _propose_scored(empty_db)

    assert len(proposed) == 1
    assert proposed[0]["score"] == pytest.approx(0.923077, abs=1e-4)
    assert proposed[0]["evidence"] == "scored match: name_sim=0.923; skipped signals: date, place"


def test_a_validity_window_far_from_the_others_fails_its_gate(empty_db):
    """Same name, four centuries apart: the name signal alone must not carry the pair."""
    _place(empty_db, "old-town", "Springfield", valid_from="1650", valid_to="1700")
    _place(empty_db, "new-town", "Springfield", valid_from="1900", valid_to="1950")

    assert _propose_scored(empty_db) == []


def test_coordinates_too_far_apart_fail_their_gate(empty_db):
    """Two towns with one name, 100 km apart: name alone is not enough, and the gate says so.

    This is the gate that stops the recipe becoming a name-merge machine - the failure mode
    the person rule's own comment calls out, where a common name collapses distinct people.
    """
    _place(empty_db, "springfield-a", "Springfield", valid_from="1850", lat=39.78, lon=-89.65)
    _place(empty_db, "springfield-b", "Springfield", valid_from="1850", lat=39.10, lon=-89.10)

    assert _propose_scored(empty_db) == []


def test_coordinates_close_enough_contribute_and_are_named_in_the_evidence(empty_db):
    _place(
        empty_db,
        "springfield-a",
        "Springfield",
        valid_from="1850",
        valid_to="1850",
        lat=39.7817,
        lon=-89.6501,
    )
    _place(
        empty_db,
        "springfield-b",
        "Springfield",
        valid_from="1851",
        valid_to="1853",
        lat=39.8017,
        lon=-89.6437,
    )

    proposed = _propose_scored(empty_db)

    assert len(proposed) == 1
    assert "name_sim=1.000" in proposed[0]["evidence"]
    assert "window_gap=1y" in proposed[0]["evidence"]
    assert "place_km=" in proposed[0]["evidence"]
    # All three signals present and passing: the score is their weighted average, and it sits
    # well above the emit threshold rather than resting on the name alone.
    assert proposed[0]["score"] > 0.75


def test_a_pair_with_only_a_name_is_still_proposed(empty_db):
    _place(empty_db, "somewhere", "Wilkesboro")
    _place(empty_db, "elsewhere", "Wilkesboro")  # same name, no dates, no coordinates

    # Name similarity is 1.0 and it is the only signal, so the pair IS proposed: an absent
    # signal renormalizes rather than disqualifying. Asserted so that "no date, no
    # coordinates" is never mistaken for "cannot be proposed" - the same behaviour that
    # produces the North Wilkesboro false positive above.
    proposed = _propose_scored(empty_db)

    assert len(proposed) == 1
    assert "skipped signals: date, place" in proposed[0]["evidence"]


def test_different_names_with_nothing_else_are_not_proposed(empty_db):
    _place(empty_db, "somewhere", "Wilkesboro")
    _place(empty_db, "elsewhere", "Abingdon")

    assert _propose_scored(empty_db) == []


def test_an_open_ended_window_is_a_claim_rather_than_a_missing_signal(empty_db):
    """ "Existed from 1778" against "existed from 1850" is not a 72-year gap: both are open."""
    _place(empty_db, "wilkesboro-a", "Wilkesboro", valid_from="1778")
    _place(empty_db, "wilkesboro-b", "Wilkesboro", valid_from="1850")

    proposed = _propose_scored(empty_db)

    assert len(proposed) == 1
    assert "window_gap=0y" in proposed[0]["evidence"]


def test_scored_proposing_twice_proposes_nothing_new(empty_db):
    _place(empty_db, "wilkesboro-a", "Wilkesboro", valid_from="1778")
    _place(empty_db, "wilkesboro-b", "Wilkesborough", valid_from="1778")
    _propose_scored(empty_db)

    assert _propose_scored(empty_db) == []
    assert empty_db.execute("SELECT count(*) FROM place_candidate").fetchone()[0] == 1


def test_a_rejected_scored_candidate_is_not_re_proposed(empty_db):
    _place(empty_db, "wilkesboro-a", "Wilkesboro", valid_from="1778")
    _place(empty_db, "wilkesboro-b", "Wilkesborough", valid_from="1778")
    candidate_id = _propose_scored(empty_db)[0]["candidate_id"]

    places.decide(empty_db, candidate_id, "rejected")

    assert _propose_scored(empty_db) == []


def test_an_unknown_strategy_is_refused(empty_db, tmp_path):
    recipe = tmp_path / "nonsense.yaml"
    recipe.write_text("id: nonsense\nstrategy: vibes\noutput: candidate\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unsupported strategy"):
        places.resolve(empty_db, recipe)


def test_the_default_run_proposes_a_pair_once_and_the_identifier_wins(empty_db):
    """``resolve_defaults`` runs the deterministic pass first, so a pair whose sources already
    agree on an identifier is proposed as a 1.0 candidate - and the scored pass adds nothing
    for that pair, because one pair is one question for the person reviewing it."""
    repo_root = Path(__file__).resolve().parents[1]
    _place(empty_db, "row-a", "Wilkesboro", valid_from="1778")
    _place(empty_db, "row-b", "Wilkesboro", valid_from="1778")
    for place_id in ("row-a", "row-b"):
        places.attach_identifier(empty_db, place_id, OHM_SCHEME, OHM_VALUE, "manual_triage")

    proposed = places.resolve_defaults(empty_db, root=repo_root)

    assert [row["method"] for row in proposed] == ["exact_identifier"]
    assert proposed[0]["score"] == 1.0
    assert empty_db.execute("SELECT method, recipe_id, score FROM place_candidate").fetchall() == [
        ("exact_identifier", "place-exact-identifier", 1.0)
    ]


def test_a_rejected_pair_is_not_re_proposed_by_the_other_recipe(empty_db):
    """The consequence of pair-level rather than per-recipe dedup, pinned: a person saying
    "these are two different places" sticks, whichever rule wanted to ask again."""
    _place(empty_db, "row-a", "Wilkesboro", valid_from="1778")
    _place(empty_db, "row-b", "Wilkesboro", valid_from="1778")
    for place_id in ("row-a", "row-b"):
        places.attach_identifier(empty_db, place_id, OHM_SCHEME, OHM_VALUE, "manual_triage")
    candidate_id = _propose_scored(empty_db)[0]["candidate_id"]
    places.decide(empty_db, candidate_id, "rejected")

    assert _propose_exact(empty_db) == []
    assert empty_db.execute("SELECT count(*) FROM place_candidate").fetchone()[0] == 1


def test_the_resolve_place_command_runs_a_recipe_and_says_which(tmp_path, capsys):
    """The CLI surface for the scored path, including the failure a person hits first.

    The recipe is named in the output on purpose: once there is more than one place recipe,
    "proposed 1 candidate" without saying which rule proposed it is not enough to act on.
    """
    from genealogy.cli import resolve_place as resolve_place_cmd

    db_path = tmp_path / "resolve-place.duckdb"
    with duckdb.connect(str(db_path)) as conn:
        conn.execute(ddl())
        _place(conn, "wilkesboro-a", "Wilkesboro", valid_from="1778")
        _place(conn, "wilkesboro-b", "Wilkesborough", valid_from="1778")

    assert resolve_place_cmd(SCORED_RECIPE, db_path) == 0
    out = capsys.readouterr().out
    assert f"proposed 1 new candidate(s) from {SCORED_RECIPE}" in out
    assert "name_sim=0.870" in out

    # A recipe that is not there is a sentence, not a traceback.
    assert resolve_place_cmd(tmp_path / "nope.yaml", db_path) == 1
    assert "no recipe at" in capsys.readouterr().err


def test_the_fixture_database_is_the_shape_the_tests_assume(db):
    """Guard against the fixture drifting into a state the assertions cannot detect."""
    assert Path("tests/fixtures/sample.ged").exists()
    assert db.execute("SELECT count(*) FROM place").fetchone()[0] == 2
