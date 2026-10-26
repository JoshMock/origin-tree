"""Identity resolution: external identifiers, and the candidates they imply.

The architecture page is blunt about the two rules this module implements: a
vendor id is never the primary key, and a join is a *declared, scored, reviewable
recipe* rather than an implicit SQL join. So resolution here produces
**candidates**, never merges. A candidate becomes a real equivalence only when a
person accepts it, and that acceptance writes a ``person_link`` row.

v0 is the deterministic half, deliberately:

* Attach an external identifier to a local person (``wikidata``, ``familysearch``,
  ``loc``, ``viaf``). The local ``person_id`` stays the key; the vendor id is a
  fact about the person, not a name for them.
* Two people carrying the same identifier value under the same scheme are the
  same individual, at score 1.0, with the identifier itself as the evidence.

The scored half — fuzzy names, tolerant dates, nearby places — needs thresholds,
and thresholds are a product decision rather than a default. Nothing here invents
one. The recipe declares which schemes are safe to match on, because a GEDCOM
xref is scoped to its own file: two sources both containing ``@I1@`` are not the
same person, and matching on that scheme would merge strangers.

Every candidate carries ``evidence``, and the schema makes it non-nullable: a
proposal that cannot say why it exists is not allowed to be stored.
"""

from __future__ import annotations

import itertools
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import yaml

from .ingest import _hash
from .links import add_link

DECISIONS = ("pending", "accepted", "rejected")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def load_recipe(path: str | Path) -> dict:
    """Read a join recipe. Raises if it is not a mapping or declares no strategy."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a join recipe (expected a mapping)")
    if not data.get("strategy"):
        raise ValueError(f"{path} declares no strategy")
    return data


def add_identifier(
    conn: duckdb.DuckDBPyConnection,
    person_id: str,
    scheme: str,
    value: str,
    source_id: str,
) -> None:
    """Attach an external identifier to a person. Idempotent on (person, scheme, value)."""
    exists = conn.execute("SELECT 1 FROM person WHERE person_id = ?", [person_id]).fetchone()
    if exists is None:
        raise ValueError(f"no person with id {person_id}")
    already = conn.execute(
        "SELECT 1 FROM person_identifier WHERE person_id = ? AND scheme = ? AND value = ?",
        [person_id, scheme, value],
    ).fetchone()
    if already is not None:
        return
    conn.execute(
        'INSERT INTO "person_identifier" (person_id, scheme, value, source_id, created_at) '
        "VALUES (?, ?, ?, ?, ?)",
        [person_id, scheme, value, source_id, _now()],
    )


def identifiers_for(conn: duckdb.DuckDBPyConnection, person_id: str) -> list[tuple[str, str, str]]:
    """Every external identifier on a person, as ``(scheme, value, source_id)``."""
    return conn.execute(
        "SELECT scheme, value, source_id FROM person_identifier "
        "WHERE person_id = ? ORDER BY scheme, value",
        [person_id],
    ).fetchall()


def _candidate_exists(conn: duckdb.DuckDBPyConnection, candidate_id: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM match_candidate WHERE candidate_id = ?", [candidate_id]
        ).fetchone()
        is not None
    )


def _already_linked(conn: duckdb.DuckDBPyConnection, left: str, right: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM person_link WHERE person_a_id = ? AND person_b_id = ?",
            [left, right],
        ).fetchone()
        is not None
    )


def resolve(conn: duckdb.DuckDBPyConnection, recipe_path: str | Path) -> list[dict]:
    """Run a recipe and store any new candidates. Returns only what was newly proposed.

    Re-running is safe and, more importantly, honest: a pair that is already
    linked or already has a candidate — accepted or rejected — is left alone, so a
    rejection is never silently re-proposed on the next run.
    """
    recipe = load_recipe(recipe_path)
    if recipe["strategy"] != "exact_identifier":
        raise ValueError(
            f"unsupported strategy {recipe['strategy']!r}: v0 implements exact_identifier only"
        )
    recipe_id = recipe.get("id", Path(recipe_path).stem)
    score = float(recipe.get("score", 1.0))
    proposed: list[dict] = []

    for scheme in recipe.get("schemes", []):
        rows = conn.execute(
            "SELECT value, person_id FROM person_identifier WHERE scheme = ? ORDER BY value, person_id",
            [scheme],
        ).fetchall()
        for value, group in itertools.groupby(rows, key=lambda r: r[0]):
            people = sorted({person_id for _value, person_id in group})
            for left, right in itertools.combinations(people, 2):
                if _already_linked(conn, left, right):
                    continue
                candidate_id = _hash("candidate", left, right, recipe_id)
                if _candidate_exists(conn, candidate_id):
                    continue
                evidence = f"both carry {scheme} {value}"
                conn.execute(
                    'INSERT INTO "match_candidate" (candidate_id, left_person_id, right_person_id, '
                    "score, method, evidence, recipe_id, decision, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        candidate_id,
                        left,
                        right,
                        score,
                        recipe["strategy"],
                        evidence,
                        recipe_id,
                        "pending",
                        _now(),
                    ],
                )
                proposed.append(
                    {
                        "candidate_id": candidate_id,
                        "left_person_id": left,
                        "right_person_id": right,
                        "score": score,
                        "evidence": evidence,
                        "recipe_id": recipe_id,
                    }
                )
    return proposed


def list_candidates(
    conn: duckdb.DuckDBPyConnection, decision: str | None = "pending"
) -> list[tuple]:
    """Candidates, newest recipe run last. ``decision=None`` returns every proposal."""
    sql = (
        "SELECT c.candidate_id, c.left_person_id, lp.canonical_name, c.right_person_id, "
        "rp.canonical_name, c.score, c.method, c.evidence, c.decision "
        "FROM match_candidate c "
        "LEFT JOIN person lp ON lp.person_id = c.left_person_id "
        "LEFT JOIN person rp ON rp.person_id = c.right_person_id "
    )
    params: list = []
    if decision is not None:
        sql += "WHERE c.decision = ? "
        params.append(decision)
    sql += "ORDER BY c.score DESC, c.created_at, c.candidate_id"
    return conn.execute(sql, params).fetchall()


def decide(
    conn: duckdb.DuckDBPyConnection,
    candidate_id: str,
    decision: str,
    source_id: str | None = None,
) -> str:
    """Accept or reject a candidate. Accepting writes the ``person_link``.

    Accepting needs ``source_id`` because the resulting link is a human assertion
    and every assertion in this system names who asserted it.
    """
    if decision not in ("accepted", "rejected"):
        raise ValueError(f"decision must be accepted or rejected, not {decision!r}")
    row = conn.execute(
        "SELECT left_person_id, right_person_id, method, recipe_id FROM match_candidate "
        "WHERE candidate_id = ?",
        [candidate_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"no candidate with id {candidate_id}")
    left, right, method, recipe_id = row
    if decision == "accepted":
        if not source_id:
            raise ValueError(
                "accepting a candidate needs --source-id: a link must name who asserted it"
            )
        add_link(
            conn,
            left,
            right,
            source_id,
            method=f"accepted_{method}",
            confidence="asserted",
            source_record_id=recipe_id,
        )
    conn.execute(
        "UPDATE match_candidate SET decision = ? WHERE candidate_id = ?", [decision, candidate_id]
    )
    return decision
