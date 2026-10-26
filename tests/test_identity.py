"""Identity resolution v0: identifiers, candidates, and the human decision.

The properties worth pinning here are the ones that keep an automated join from
quietly merging strangers:

* a candidate is never a link — accepting one is a separate, attributable act;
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
                "claims": {},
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
