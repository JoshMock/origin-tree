"""Curated person links: the join that makes "derived" mean something.

``Person`` and ``Event`` carry no ``source_id``; provenance lives on the
assertion. That only pays off when a second dataset can attach evidence to the
*same* person — which needs an explicit statement that two person ids denote one
individual. This module records those statements and nothing else.

v0 scope: links are curated. No matching algorithm runs, no score is computed,
no threshold is tuned. A human (or a later pipeline someone writes on purpose)
says "these are the same person", and the row keeps who said so. Automatic
matching is a separate, harder problem whose thresholds are a product decision,
so it stays out of the ingestion path until it is designed.

Pairs are stored in ascending id order. That makes the row symmetric by
construction: ``(A, B)`` and ``(B, A)`` hash to the same ``link_id``, so a
re-run or a careless caller cannot record the same equivalence twice.
"""

from __future__ import annotations

from datetime import datetime, timezone

import duckdb

from .ingest import _hash


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add_link(
    conn: duckdb.DuckDBPyConnection,
    person_a: str,
    person_b: str,
    source_id: str,
    method: str = "manual_curated",
    confidence: str = "asserted",
    source_record_id: str | None = None,
) -> str:
    """Record that two person ids are the same individual. Returns the link id.

    Idempotent: the id hashes the ordered pair plus the asserting source, so
    repeating the call inserts nothing new.
    """
    if person_a == person_b:
        raise ValueError("a person cannot be linked to themselves")
    for pid in (person_a, person_b):
        exists = conn.execute("SELECT 1 FROM person WHERE person_id = ?", [pid]).fetchone()
        if exists is None:
            raise ValueError(f"no person with id {pid}")
    a, b = sorted((person_a, person_b))
    link_id = _hash("person_link", a, b, source_id)
    # v0 has no primary keys or unique constraints (they are schema decisions, not
    # mechanical ones), so idempotency is enforced here rather than by the database.
    already = conn.execute("SELECT 1 FROM person_link WHERE link_id = ?", [link_id]).fetchone()
    if already is not None:
        return link_id
    conn.execute(
        'INSERT INTO "person_link" '
        '(link_id, person_a_id, person_b_id, method, confidence, source_id, '
        "source_record_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [link_id, a, b, method, confidence, source_id, source_record_id, _now()],
    )
    return link_id


def links_for(conn: duckdb.DuckDBPyConnection, person_id: str) -> list[tuple[str, str, str]]:
    """Every person id linked to this one, as ``(other_id, method, confidence)``."""
    return conn.execute(
        """
        SELECT CASE WHEN person_a_id = ? THEN person_b_id ELSE person_a_id END,
               method, confidence
        FROM person_link
        WHERE person_a_id = ? OR person_b_id = ?
        ORDER BY method, 1
        """,
        [person_id, person_id, person_id],
    ).fetchall()
