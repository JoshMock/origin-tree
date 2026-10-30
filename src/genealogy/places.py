"""Place identity: what a place *is*, and the join between two rows for one place.

The mirror of ``links.py`` plus the identifier half of ``identity.py``, for places
rather than people, and it exists because of a gap the catalog found rather than a
design preference. A GEDCOM place string ("Wilkes County, North Carolina") becomes a
``place`` row with a name and nothing else; a gazetteer entry becomes a different
``place`` row with coordinates and an id. Nothing joined them, and a place row could
not even state which external id it was known by, because the only field that could
carry one was inside an assertion.

Two things fix that, and they are deliberately different tables:

* ``place_identifier`` - what this row is known *as* in another system. Written by the
  adapters that know it (a Wikidata QID, an OpenHistoricalMap element id), so it is
  data, not a human decision.
* ``place_link`` / ``place_candidate`` - a claim that two rows are one place. A
  candidate is machine output; a link is a human decision, and only
  :func:`decide` writes one. Same rule as people: **a candidate is never a link**.

v0 scope, stated so it is not mistaken for a bug: the only proposal path is
``exact_identifier`` - two place rows carrying the same identifier under one scheme
are proposed with score 1.0. That needs no threshold, which is why it is the one that
ships. Any name/date/distance-based place matching needs numbers Josh sets, so it is
scoped in the plan rather than guessed at here.
"""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import combinations

import duckdb

from .ingest import _hash


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _require_place(conn: duckdb.DuckDBPyConnection, place_id: str) -> None:
    if conn.execute("SELECT 1 FROM place WHERE place_id = ?", [place_id]).fetchone() is None:
        raise ValueError(f"no place with id {place_id}")


def attach_identifier(
    conn: duckdb.DuckDBPyConnection,
    place_id: str,
    scheme: str,
    value: str,
    source_id: str,
) -> None:
    """Attach an external identifier to a place. Idempotent on (place, scheme, value).

    Refuses an empty scheme or value: an identifier row that says nothing is worse
    than a missing one, because it looks like the row is identified.

    The check is on three columns while the primary key is four, mirroring
    ``identity.attach_identifier`` for people exactly — so a second source asserting the
    same identifier is **dropped, not recorded as a second attestation**, and the row
    keeps whichever source got there first. That is the shipped behaviour, not an
    accident of this function: whether an identifier should carry every attesting source
    or only the first is a question for Josh (see the backlog), and changing it in one
    path while the other keeps the old rule would be worse than the divergence itself.
    """
    if not scheme or not value:
        raise ValueError("a place identifier needs both a scheme and a value")
    _require_place(conn, place_id)
    already = conn.execute(
        "SELECT 1 FROM place_identifier WHERE place_id = ? AND scheme = ? AND value = ?",
        [place_id, scheme, value],
    ).fetchone()
    if already is not None:
        return
    conn.execute(
        'INSERT INTO "place_identifier" (place_id, scheme, value, source_id, created_at) '
        "VALUES (?, ?, ?, ?, ?)",
        [place_id, scheme, value, source_id, _now()],
    )


def identifiers_for(conn: duckdb.DuckDBPyConnection, place_id: str) -> list[tuple[str, str, str]]:
    """Every external identifier on a place, as ``(scheme, value, source_id)``."""
    return conn.execute(
        "SELECT scheme, value, source_id FROM place_identifier "
        "WHERE place_id = ? ORDER BY scheme, value",
        [place_id],
    ).fetchall()


def add_link(
    conn: duckdb.DuckDBPyConnection,
    place_a: str,
    place_b: str,
    source_id: str,
    method: str = "manual_curated",
    confidence: str = "asserted",
    source_record_id: str | None = None,
) -> str:
    """Record that two place ids are the same place. Returns the link id.

    Idempotent: the id hashes the ordered pair plus the asserting source, so repeating
    the call inserts nothing new. Pairs are stored in ascending id order, so ``(A, B)``
    and ``(B, A)`` are one link and cannot both exist.
    """
    if place_a == place_b:
        raise ValueError("a place cannot be linked to itself")
    for pid in (place_a, place_b):
        _require_place(conn, pid)
    a, b = sorted((place_a, place_b))
    link_id = _hash("place_link", a, b, source_id)
    if conn.execute("SELECT 1 FROM place_link WHERE link_id = ?", [link_id]).fetchone() is not None:
        return link_id
    conn.execute(
        'INSERT INTO "place_link" (link_id, place_a_id, place_b_id, method, confidence, '
        "source_id, source_record_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [link_id, a, b, method, confidence, source_id, source_record_id, _now()],
    )
    return link_id


def links_for(conn: duckdb.DuckDBPyConnection, place_id: str) -> list[tuple[str, str, str]]:
    """Every place id linked to this one, as ``(other_id, method, confidence)``."""
    return conn.execute(
        """
        SELECT CASE WHEN place_a_id = ? THEN place_b_id ELSE place_a_id END,
               method, confidence
        FROM place_link
        WHERE place_a_id = ? OR place_b_id = ?
        ORDER BY method, 1
        """,
        [place_id, place_id, place_id],
    ).fetchall()


def _linked(conn: duckdb.DuckDBPyConnection, left: str, right: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM place_link WHERE place_a_id = ? AND place_b_id = ?", [left, right]
        ).fetchone()
        is not None
    )


def _candidate_exists(conn: duckdb.DuckDBPyConnection, candidate_id: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM place_candidate WHERE candidate_id = ?", [candidate_id]
        ).fetchone()
        is not None
    )


def propose_shared_identifier_candidates(
    conn: duckdb.DuckDBPyConnection, recipe_id: str = "place_identifier_exact"
) -> list[dict]:
    """Propose a candidate for every pair of place rows sharing one identifier.

    The deterministic path, and the only one that ships: an exact match on a declared
    identifier needs no threshold and no scoring, so there is no number here for anyone
    to have invented. Two rows carrying the same Wikidata item or the same OHM element
    are the same place, and the pair is proposed - not linked - for a person to decide.

    Re-running is safe and honest: a pair already linked, or already carrying a
    candidate (accepted *or* rejected), is left alone, so a rejection is never silently
    re-proposed on the next run.
    """
    rows = conn.execute(
        "SELECT scheme, value, place_id FROM place_identifier ORDER BY scheme, value, place_id"
    ).fetchall()
    seen: dict[tuple[str, str], set[str]] = {}
    for scheme, value, place_id in rows:
        seen.setdefault((scheme, value), set()).add(place_id)

    proposed: list[dict] = []
    for (scheme, value), places in sorted(seen.items()):
        for left, right in combinations(sorted(places), 2):
            if _linked(conn, left, right):
                continue
            candidate_id = _hash("place_candidate", left, right, recipe_id)
            if _candidate_exists(conn, candidate_id):
                continue
            evidence = f"both carry {scheme} {value}"
            conn.execute(
                'INSERT INTO "place_candidate" (candidate_id, left_place_id, right_place_id, '
                "score, method, evidence, recipe_id, decision, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    candidate_id,
                    left,
                    right,
                    1.0,
                    "exact_identifier",
                    evidence,
                    recipe_id,
                    "pending",
                    _now(),
                ],
            )
            proposed.append(
                {
                    "candidate_id": candidate_id,
                    "left_place_id": left,
                    "right_place_id": right,
                    "score": 1.0,
                    "evidence": evidence,
                    "recipe_id": recipe_id,
                }
            )
    return proposed


def list_candidates(
    conn: duckdb.DuckDBPyConnection, decision: str | None = "pending"
) -> list[tuple]:
    """Place candidates with both names resolved. ``decision=None`` returns everything."""
    sql = (
        "SELECT c.candidate_id, c.left_place_id, lp.name, c.right_place_id, rp.name, "
        "c.score, c.method, c.evidence, c.decision "
        "FROM place_candidate c "
        "LEFT JOIN place lp ON lp.place_id = c.left_place_id "
        "LEFT JOIN place rp ON rp.place_id = c.right_place_id "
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
    """Accept or reject a place candidate. Accepting writes the ``place_link``.

    Accepting needs ``source_id`` because the resulting link is a human assertion, and
    every assertion in this system names who asserted it. Rejecting keeps the row and
    records the decision, so the proposal is not resurrected by the next run.
    """
    if decision not in ("accepted", "rejected"):
        raise ValueError(f"decision must be accepted or rejected, not {decision!r}")
    row = conn.execute(
        "SELECT left_place_id, right_place_id, method, recipe_id FROM place_candidate "
        "WHERE candidate_id = ?",
        [candidate_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"no place candidate with id {candidate_id}")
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
        "UPDATE place_candidate SET decision = ? WHERE candidate_id = ?", [decision, candidate_id]
    )
    return decision
