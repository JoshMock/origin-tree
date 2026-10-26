"""Read side: answer "why do you believe this?" for a person.

The query layer's only job is to resolve ids into readable claims without losing the pointer back to
the record. Every line printed by :func:`person_report` traces to one assertion row, and every
assertion row names its source and the record inside that source.

Deliberately plain text. A terminal that can read JSON can pipe ``--json`` later; readable output now
is what makes the provenance spine checkable by hand.
"""

from __future__ import annotations

import duckdb

_CLAIMS_SQL = """
SELECT a.predicate, a.object_id, a.source_id, a.source_record_id, a.confidence, a.method,
       e.type AS event_type, e.date_start AS event_date, p.name AS place_name
FROM assertion a
LEFT JOIN event e ON a.predicate = 'has_event' AND e.event_id = a.object_id
LEFT JOIN place p ON e.place_id = p.place_id
WHERE a.subject_id = ?
ORDER BY a.predicate, e.date_start, a.object_id
"""

_PEOPLE_SQL = """
SELECT person_id, canonical_name, sex, birth_date, death_date
FROM person
ORDER BY canonical_name, person_id
"""


_LABELS = {
    "has_name": "name",
    "has_event": "event",
    "has_relationship": "relationship",
}


def _label(predicate: str) -> str:
    return _LABELS.get(predicate, predicate)


def _sex_label(sex: str | None) -> str | None:
    if not sex:
        return None
    return {"M": "male", "F": "female", "U": "unknown"}.get(sex, sex)


def _describe_claim(row: tuple) -> str:
    predicate, obj, _source, _record, _confidence, _method, event_type, event_date, place = row
    if predicate == "has_event":
        parts = [event_type or "Event"]
        if event_date:
            parts.append(str(event_date))
        if place:
            parts.append(str(place))
        return " — ".join(parts)
    if predicate == "has_name":
        return str(obj)
    return f"{predicate}: {obj}"


def person_report(conn: duckdb.DuckDBPyConnection, person_id: str) -> str | None:
    """Render one person and every assertion about them. None when the id is unknown."""
    row = conn.execute(
        "SELECT person_id, canonical_name, sex, birth_date, death_date FROM person WHERE person_id = ?",
        [person_id],
    ).fetchone()
    if row is None:
        return None
    pid, name, sex, birth, death = row
    facts = []
    if _sex_label(sex):
        facts.append(_sex_label(sex))
    if birth:
        facts.append(f"born {birth}")
    if death:
        facts.append(f"died {death}")
    lines = [f"{name}" + (f" ({', '.join(facts)})" if facts else ""), f"person_id {pid}", "", "Claims"]
    claims = conn.execute(_CLAIMS_SQL, [pid]).fetchall()
    if not claims:
        lines.append("  (none)")
    for claim in claims:
        predicate, _obj, source, record, confidence, method = claim[:6]
        lines.append(f"  {_label(predicate):<12} {_describe_claim(claim)}")
        pointer = f"{record} " if record else ""
        lines.append(f"      source {source} [gedcom_record] {pointer}({confidence}, {method})".rstrip())
    sources = {c[2] for c in claims}
    lines.append("")
    lines.append(f"{len(claims)} claims from {len(sources)} source(s)")
    return "\n".join(lines)


def list_people(conn: duckdb.DuckDBPyConnection) -> list[tuple]:
    """Every person, cheapest possible projection for the listing command."""
    return conn.execute(_PEOPLE_SQL).fetchall()
