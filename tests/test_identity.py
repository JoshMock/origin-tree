"""Identity resolution v0: identifiers, candidates, and the human decision.

The properties worth pinning here are the ones that keep an automated join from
quietly merging strangers:

* a candidate is never a link - accepting one is a separate, attributable act;
* every candidate says why it exists;
* a scheme that is not declared safe is never matched on, because a GEDCOM xref
  is scoped to its own file and ``@I1@`` in two files is not one person;
* a rejection is remembered, so re-running the recipe cannot resurrect it.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from genealogy.identity import (
    _haversine_km,
    _name_similarity,
    _year_gap,
    add_identifier,
    decide,
    identifiers_for,
    list_candidates,
    load_recipe,
    resolve,
)
from genealogy.ingest import ingest_file, insert
from genealogy.links import links_for
from genealogy.query import person_report
from genealogy.schema import ddl

FIXTURE = Path(__file__).parent / "fixtures" / "sample.ged"
SOURCE = "identity-test"
RECIPE = Path(__file__).parent.parent / "joins" / "identity" / "deterministic.yaml"
SCORED_RECIPE = Path(__file__).parent.parent / "joins" / "identity" / "scored.yaml"


def _seed(conn, source=SOURCE):
    insert(conn, ingest_file(FIXTURE, source), source)


@pytest.fixture()
def db(tmp_path):
    conn = duckdb.connect(str(tmp_path / "identity.duckdb"))
    conn.execute(ddl())
    _seed(conn)
    try:
        yield conn
    finally:
        conn.close()


def _people(conn, n=2) -> list[str]:
    rows = conn.execute("SELECT person_id FROM person ORDER BY person_id LIMIT ?", [n]).fetchall()
    assert len(rows) == n
    return [r[0] for r in rows]


def test_recipe_declares_its_strategy_and_schemes():
    recipe = load_recipe(RECIPE)
    assert recipe["strategy"] == "exact_identifier"
    assert "wikidata" in recipe["schemes"]


def test_recipe_without_a_strategy_is_refused(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("id: nope\n", encoding="utf-8")
    with pytest.raises(ValueError, match="strategy"):
        load_recipe(path)


def test_add_identifier_is_idempotent(db):
    a, _b = _people(db)
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    assert identifiers_for(db, a) == [("wikidata", "Q42", "curator:josh")]


def test_a_second_source_asserting_the_same_identifier_keeps_both_attestations(db):
    """Decision 27: an identifier carries every source that attested it.

    The primary key includes source_id, so the second source is a second row, not a
    duplicate. Losing it would lose the record of who else said the identifier was right.
    """
    a, _b = _people(db)
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    add_identifier(db, a, "wikidata", "Q42", "wikidata_api")

    assert identifiers_for(db, a) == [
        ("wikidata", "Q42", "curator:josh"),
        ("wikidata", "Q42", "wikidata_api"),
    ]


def test_identifier_on_unknown_person_is_refused(db):
    with pytest.raises(ValueError, match="no person with id"):
        add_identifier(db, "nobody", "wikidata", "Q42", "curator:josh")


def test_shared_identifier_proposes_a_candidate_not_a_link(db):
    a, b = _people(db)
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    add_identifier(db, b, "wikidata", "Q42", "curator:josh")
    proposed = resolve(db, RECIPE)
    assert len(proposed) == 1
    assert proposed[0]["score"] == 1.0
    assert "wikidata Q42" in proposed[0]["evidence"]
    # The whole point: proposing is not merging.
    assert links_for(db, a) == []


def test_resolve_is_re_runnable_without_duplicating(db):
    a, b = _people(db)
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    add_identifier(db, b, "wikidata", "Q42", "curator:josh")
    first = resolve(db, RECIPE)
    second = resolve(db, RECIPE)
    assert len(first) == 1
    assert second == []
    assert len(list_candidates(db)) == 1


def test_undeclared_scheme_is_never_matched_on(db):
    """A GEDCOM xref is scoped to its file: @I1@ twice is not one person."""
    a, b = _people(db)
    add_identifier(db, a, "gedcom", "@I1@", "file-a")
    add_identifier(db, b, "gedcom", "@I1@", "file-b")
    assert resolve(db, RECIPE) == []
    assert list_candidates(db) == []


def test_accepting_writes_the_link_and_the_report_shows_it(db):
    a, b = _people(db)
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    add_identifier(db, b, "wikidata", "Q42", "curator:josh")
    candidate_id = resolve(db, RECIPE)[0]["candidate_id"]
    decide(db, candidate_id, "accepted", "curator:josh")
    assert links_for(db, a)[0][0] == b
    report = person_report(db, a)
    assert report is not None
    assert "Same individual as" in report
    # The accepted link names the recipe that produced it, so the join is auditable.
    assert "accepted_exact_identifier" in report


def test_accepting_needs_an_attributing_source(db):
    a, b = _people(db)
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    add_identifier(db, b, "wikidata", "Q42", "curator:josh")
    candidate_id = resolve(db, RECIPE)[0]["candidate_id"]
    with pytest.raises(ValueError, match="source-id"):
        decide(db, candidate_id, "accepted")
    assert links_for(db, a) == []


def test_rejection_is_remembered(db):
    a, b = _people(db)
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    add_identifier(db, b, "wikidata", "Q42", "curator:josh")
    candidate_id = resolve(db, RECIPE)[0]["candidate_id"]
    decide(db, candidate_id, "rejected")
    assert links_for(db, a) == []
    # Re-running the recipe must not resurrect a human's decision.
    assert resolve(db, RECIPE) == []
    assert list_candidates(db, "pending") == []
    assert len(list_candidates(db, "rejected")) == 1


def test_linked_pair_is_not_reproposed(db):
    a, b = _people(db)
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    add_identifier(db, b, "wikidata", "Q42", "curator:josh")
    decide(db, resolve(db, RECIPE)[0]["candidate_id"], "accepted", "curator:josh")
    assert resolve(db, RECIPE) == []


def test_unknown_candidate_is_refused(db):
    with pytest.raises(ValueError, match="no candidate"):
        decide(db, "does-not-exist", "accepted", "curator:josh")


def test_decision_vocabulary_is_enforced(db):
    with pytest.raises(ValueError, match="accepted or rejected"):
        decide(db, "whatever", "maybe")


def test_wikidata_import_records_the_identifier():
    """The adapter must leave the QID retrievable, or nothing can ever join to it."""
    from genealogy.wikidata import load_manifest, normalise

    payload = {
        "entities": {
            "Q42": {
                "id": "Q42",
                "labels": {"en": {"language": "en", "value": "Douglas Adams"}},
                "claims": {
                    "P31": [
                        {
                            "rank": "normal",
                            "mainsnak": {
                                "datavalue": {
                                    "value": {
                                        "entity-type": "item",
                                        "numeric-id": 5,
                                        "id": "Q5",
                                    }
                                }
                            },
                        }
                    ]
                },
            }
        }
    }
    manifest = load_manifest(Path(__file__).parent.parent / "sources" / "wikidata.yaml")
    result = normalise(payload, manifest)
    assert result.identifiers == [
        {
            "person_id": result.people[0]["person_id"],
            "scheme": "wikidata",
            "value": "Q42",
            "source_id": "wikidata",
            "created_at": result.identifiers[0]["created_at"],
        }
    ]


def _insert_person(conn, person_id, name, birth_date=None, birth_place_id=None):
    """Insert a person plus (optionally) a birth event tied to a place."""
    conn.execute(
        'INSERT INTO "person" (person_id, canonical_name, sex, birth_date, death_date) '
        "VALUES (?, ?, ?, ?, ?)",
        [person_id, name, None, birth_date, None],
    )
    if birth_date is not None or birth_place_id is not None:
        event_id = f"evt-{person_id}"
        conn.execute(
            'INSERT INTO "event" (event_id, type, date_start, date_end, place_id) '
            "VALUES (?, 'Birth', ?, ?, ?)",
            [event_id, birth_date, None, birth_place_id],
        )
        conn.execute(
            'INSERT INTO "participation" (event_id, person_id, role) VALUES (?, ?, ?)',
            [event_id, person_id, "principal"],
        )


def _insert_place(conn, place_id, name, lat=None, lon=None):
    conn.execute(
        'INSERT INTO "place" (place_id, name, latitude, longitude) VALUES (?, ?, ?, ?)',
        [place_id, name, lat, lon],
    )


@pytest.fixture()
def scored_db(tmp_path):
    conn = duckdb.connect(str(tmp_path / "scored.duckdb"))
    conn.execute(ddl())
    try:
        yield conn
    finally:
        conn.close()


def test_scored_recipe_loads_with_thresholds_and_weights():
    recipe = load_recipe(SCORED_RECIPE)
    assert recipe["strategy"] == "scored"
    assert recipe["thresholds"]["name_similarity"] == 0.85
    assert recipe["thresholds"]["birth_date_years"] == 2
    assert recipe["thresholds"]["birth_place_km"] == 25
    assert recipe["weights"] == {"name": 0.5, "date": 0.3, "place": 0.2}
    assert recipe["output"] == "candidate"


def test_name_similarity_signal_on_its_own():
    assert _name_similarity("John Doe", "John Doe") == 1.0
    sim = _name_similarity("John Doe", "Jon Doe")
    assert sim is not None and sim > 0.85
    sim2 = _name_similarity("John Doe", "Jane Smith")
    assert sim2 is not None and sim2 < 0.5
    assert _name_similarity(None, "John Doe") is None
    assert _name_similarity("John Doe", "") is None


def test_year_gap_signal_on_its_own():
    assert _year_gap("1 JAN 1900", "1 JAN 1900") == 0
    assert _year_gap("1 JAN 1900", "ABT 1901") == 1
    assert _year_gap("1 JAN 1900", "1 JAN 1905") == 5
    assert _year_gap(None, "1 JAN 1900") is None
    assert _year_gap("no year here", "1 JAN 1900") is None


def test_haversine_known_distance():
    # London to Paris is roughly 340 km; accept a 5% tolerance for the sphere model.
    km = _haversine_km(51.5074, -0.1278, 48.8566, 2.3522)
    assert 330 < km < 350


def test_scored_all_three_signals_pass_produces_candidate(scored_db):
    _insert_place(scored_db, "p1", "Home", lat=44.0, lon=-73.0)
    _insert_place(scored_db, "p2", "Home variant", lat=44.001, lon=-73.001)
    _insert_person(scored_db, "A", "John Doe", "1 JAN 1900", "p1")
    _insert_person(scored_db, "B", "Jon Doe", "ABT 1901", "p2")
    proposed = resolve(scored_db, SCORED_RECIPE)
    assert len(proposed) == 1
    c = proposed[0]
    assert 0.0 < c["score"] < 1.0
    assert c["score"] >= 0.7
    assert "name_sim=" in c["evidence"]
    assert "date_gap=" in c["evidence"]
    assert "place_km=" in c["evidence"]


def test_scored_name_below_threshold_no_candidate(scored_db):
    _insert_person(scored_db, "A", "John Doe", "1 JAN 1900")
    _insert_person(scored_db, "B", "Jane Smith", "1 JAN 1900")
    assert resolve(scored_db, SCORED_RECIPE) == []


def test_scored_date_below_threshold_no_candidate(scored_db):
    _insert_person(scored_db, "A", "John Doe", "1 JAN 1900")
    _insert_person(scored_db, "B", "John Doe", "1 JAN 1910")
    assert resolve(scored_db, SCORED_RECIPE) == []


def test_scored_place_below_threshold_no_candidate(scored_db):
    _insert_place(scored_db, "p1", "A", lat=0.0, lon=0.0)
    _insert_place(scored_db, "p2", "B", lat=1.0, lon=1.0)
    _insert_person(scored_db, "A", "John Doe", "1 JAN 1900", "p1")
    _insert_person(scored_db, "B", "John Doe", "1 JAN 1900", "p2")
    assert resolve(scored_db, SCORED_RECIPE) == []


def test_scored_every_gate_passes_but_combination_below_emit_proposes_nothing(scored_db):
    """The emit threshold, not the gates, is what binds near a boundary.

    Pinned because it is easy to mistake for a bug. Identical names (1.0), a birth
    gap exactly at the 2-year gate and a place just inside 25 km both score 0.0 on
    their own signal, so the combination lands at the name weight alone and is not
    worth proposing. That is the deliberate precision-first bias: near-boundary
    pairs stay unproposed rather than filling the review queue.
    """
    _insert_place(scored_db, "p1", "A", lat=0.0, lon=0.0)
    _insert_place(scored_db, "p2", "B", lat=0.0, lon=0.224)  # ~24.9 km at the equator
    _insert_person(scored_db, "A", "John Doe", "1 JAN 1900", "p1")
    _insert_person(scored_db, "B", "John Doe", "1 JAN 1902", "p2")
    assert resolve(scored_db, SCORED_RECIPE) == []


def test_scored_missing_coordinates_skips_place_signal(scored_db):
    """No coordinates on either place: proximity is skipped, not faked to zero."""
    _insert_place(scored_db, "p1", "Somewhere")
    _insert_place(scored_db, "p2", "Elsewhere")
    _insert_person(scored_db, "A", "John Doe", "1 JAN 1900", "p1")
    _insert_person(scored_db, "B", "John Doe", "1 JAN 1900", "p2")
    proposed = resolve(scored_db, SCORED_RECIPE)
    assert len(proposed) == 1
    assert "skipped signals: place" in proposed[0]["evidence"]
    assert "place_km=" not in proposed[0]["evidence"]


def test_scored_no_usable_signal_proposes_nothing(scored_db):
    """Both people have no date and no place and empty names: nothing to score, no candidate."""
    _insert_person(scored_db, "A", "", None)
    _insert_person(scored_db, "B", "", None)
    assert resolve(scored_db, SCORED_RECIPE) == []


def test_scored_re_run_does_not_duplicate(scored_db):
    _insert_person(scored_db, "A", "John Doe", "1 JAN 1900")
    _insert_person(scored_db, "B", "John Doe", "1 JAN 1900")
    first = resolve(scored_db, SCORED_RECIPE)
    second = resolve(scored_db, SCORED_RECIPE)
    assert len(first) == 1
    assert second == []


def test_scored_rejection_is_not_resurrected(scored_db):
    _insert_person(scored_db, "A", "John Doe", "1 JAN 1900")
    _insert_person(scored_db, "B", "John Doe", "1 JAN 1900")
    candidate_id = resolve(scored_db, SCORED_RECIPE)[0]["candidate_id"]
    decide(scored_db, candidate_id, "rejected")
    assert resolve(scored_db, SCORED_RECIPE) == []
    assert len(list_candidates(scored_db, "rejected")) == 1


def test_scored_does_not_write_a_link(scored_db):
    """A candidate is not a link. Accepting writes one; proposing does not."""
    _insert_person(scored_db, "A", "John Doe", "1 JAN 1900")
    _insert_person(scored_db, "B", "John Doe", "1 JAN 1900")
    resolve(scored_db, SCORED_RECIPE)
    assert links_for(scored_db, "A") == []
    assert links_for(scored_db, "B") == []


def test_scored_evidence_names_matched_and_missing_signals(scored_db):
    """Evidence must say which signals fired and which were skipped."""
    _insert_person(scored_db, "A", "John Doe", "1 JAN 1900")
    _insert_person(scored_db, "B", "John Doe", "1 JAN 1900")
    proposed = resolve(scored_db, SCORED_RECIPE)
    assert len(proposed) == 1
    evidence = proposed[0]["evidence"]
    assert "name_sim=" in evidence
    assert "date_gap=" in evidence
    assert "skipped signals: place" in evidence


def test_pair_is_not_queued_twice_by_two_recipes(db, tmp_path):
    """One question, one row: a second recipe must not re-queue a pair already proposed.

    The candidate id includes the recipe, so id-only dedup lets the same two people sit in
    the review queue twice with different evidence. The place path already dedupes at the
    pair level; this pins the person path to the same behaviour.
    """
    a, b = _people(db)
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    add_identifier(db, b, "wikidata", "Q42", "curator:josh")

    second = tmp_path / "deterministic-copy.yaml"
    second.write_text(
        RECIPE.read_text(encoding="utf-8").replace(
            "id: exact-identifier", "id: exact-identifier-copy"
        ),
        encoding="utf-8",
    )

    first = resolve(db, RECIPE)
    assert len(first) == 1
    again = resolve(db, second)
    assert again == []
    assert len(list_candidates(db, "pending")) == 1


def test_rejected_pair_is_not_reproposed_by_another_recipe(db, tmp_path):
    """A human's rejection outlives the recipe that surfaced it."""
    a, b = _people(db)
    add_identifier(db, a, "wikidata", "Q42", "curator:josh")
    add_identifier(db, b, "wikidata", "Q42", "curator:josh")

    second = tmp_path / "deterministic-copy.yaml"
    second.write_text(
        RECIPE.read_text(encoding="utf-8").replace(
            "id: exact-identifier", "id: exact-identifier-copy"
        ),
        encoding="utf-8",
    )

    candidate_id = resolve(db, RECIPE)[0]["candidate_id"]
    decide(db, candidate_id, "rejected")
    assert resolve(db, second) == []
    assert len(list_candidates(db, "rejected")) == 1


def test_unsupported_strategy_is_refused(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: nope\nstrategy: magic\noutput: candidate\n", encoding="utf-8")
    conn = duckdb.connect(":memory:")
    conn.execute(ddl())
    try:
        with pytest.raises(ValueError, match="unsupported strategy"):
            resolve(conn, bad)
    finally:
        conn.close()
