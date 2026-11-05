"""Read side: answer "why do you believe this?" for a person.

The query layer's only job is to resolve ids into readable claims without losing the pointer back to
the record. Every line printed by :func:`person_report` traces to one assertion row, and every
assertion row names its source and the record inside that source.

Deliberately plain text. A terminal that can read JSON can pipe ``--json`` later; readable output now
is what makes the provenance spine checkable by hand.
"""

from __future__ import annotations

import re

import duckdb

#: Width of the snippet window shown in a report. OCR snippets arrive as one long
#: line and run to about a thousand characters, which drowns every other claim.
SNIPPET_WIDTH = 240

_TAG_RE = re.compile(r"\[\[/?tag\]\]")
_WHITESPACE_RE = re.compile(r"\s+")


def display_snippet(snippet: str | None, width: int = SNIPPET_WIDTH) -> str | None:
    """Collapse OCR whitespace and crop a long snippet to a readable window.

    The ``[[tag]]`` markers are stripped because they are an API artefact, not
    text a reader should see. The window is centred on the first marker rather
    than taken from the head, because the head of a newspaper column is rarely
    where the name is and a head-crop would hide the very thing being cited.
    """
    if not snippet:
        return None
    text = _WHITESPACE_RE.sub(" ", str(snippet)).strip()
    if not text:
        return None
    # Find the first tag before stripping, so we know where to centre the window.
    # Then strip tags from the full text, so a tag split across the crop boundary
    # cannot leave a partial ``[[/ta`` behind.
    marker = _TAG_RE.search(text)
    original_anchor = marker.start() if marker else 0
    # Count tag characters before the anchor to adjust the position after stripping.
    tags_before = sum(len(m.group()) for m in _TAG_RE.finditer(text[:original_anchor]))
    text = _TAG_RE.sub("", text)
    anchor = original_anchor - tags_before
    start = max(0, anchor - width // 3)
    end = min(len(text), start + width)
    start = max(0, end - width)
    cropped = text[start:end].strip()
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(text) else ""
    return f"{prefix}{cropped}{suffix}"


_CLAIMS_SQL = """
SELECT a.predicate, a.object_id, a.source_id, a.source_record_id, a.confidence, a.method,
       e.type AS event_type, e.date_start AS event_date, p.name AS place_name,
       r.title AS record_title, r.record_date AS record_date, r.snippet AS record_snippet,
       r.record_url AS record_url, r.record_kind AS record_kind,
       s.title AS source_record_title
FROM assertion a
LEFT JOIN event e ON a.predicate = 'has_event' AND e.event_id = a.object_id
LEFT JOIN place p ON (a.predicate = 'has_event' AND e.place_id = p.place_id)
                  OR (a.predicate IN ('birthplace', 'deathplace') AND p.place_id = a.object_id)
LEFT JOIN record r ON a.predicate IN ('mentioned_in', 'buried_at', 'name_lead', 'name_lead_rejected') AND r.record_id = a.object_id
LEFT JOIN source_record s ON s.source_record_id = a.source_record_id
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
    "has_sex": "sex",
    "birth_date": "born",
    "death_date": "died",
    "birthplace": "born at",
    "deathplace": "died at",
    "father": "father",
    "mother": "mother",
    "spouse": "spouse",
    "occupation": "occupation",
    "mentioned_in": "mentioned in",
    "name_lead": "name lead (not evidence)",
    "name_lead_rejected": "name lead (rejected)",
    "buried_at": "buried (Hart Island)",
}


def _label(predicate: str) -> str:
    return _LABELS.get(predicate, predicate)


def _sex_label(sex: str | None) -> str | None:
    if not sex:
        return None
    return {"M": "male", "F": "female", "U": "unknown"}.get(sex, sex)


def _describe_claim(row: tuple, include_date: bool = True) -> str:
    predicate = row[0]
    obj = row[1]
    event_type = row[6]
    event_date = row[7]
    place = row[8]
    record_title = row[9] if len(row) > 9 else None
    record_date = row[10] if len(row) > 10 else None
    record_snippet = row[11] if len(row) > 11 else None
    if predicate == "has_event":
        parts = [event_type or "Event"]
        if include_date and event_date:
            parts.append(str(event_date))
        if place:
            parts.append(str(place))
        return " - ".join(parts)
    if predicate == "has_name":
        return str(obj)
    if predicate in ("birthplace", "deathplace") and place:
        return str(place)
    if predicate in ("mentioned_in", "name_lead", "name_lead_rejected"):
        parts = []
        if record_title:
            parts.append(str(record_title))
        if include_date and record_date:
            parts.append(str(record_date))
        if record_snippet:
            trimmed = display_snippet(str(record_snippet))
            if trimmed:
                parts.append(repr(trimmed))
        return " - ".join(parts) if parts else str(obj)
    if predicate == "buried_at":
        # A Hart Island municipal burial record. The title carries the name as
        # the source recorded it; the snippet carries place of death and age.
        # The line must say plainly that this is a Hart Island burial, not
        # independent confirmation of a death the tree already has.
        parts = ["Hart Island municipal burial"]
        if record_title:
            parts.append(str(record_title))
        if include_date and record_date:
            parts.append(str(record_date))
        if record_snippet:
            parts.append(str(record_snippet))
        return " - ".join(parts)
    if predicate in _LABELS:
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
    lines = [
        f"{name}" + (f" ({', '.join(facts)})" if facts else ""),
        f"person_id {pid}",
        "",
        "Claims",
    ]
    claims = conn.execute(_CLAIMS_SQL, [pid]).fetchall()
    if not claims:
        lines.append("  (none)")
    for claim in claims:
        predicate, _obj, source, record, confidence, method = claim[:6]
        lines.append(f"  {_label(predicate):<12} {_describe_claim(claim)}")
        # A GEDCOM block's row states the label the file itself used; an
        # external artifact's pointer is already its URL. Falling back to the
        # raw pointer keeps a row written before source_record existed readable.
        pointer_value = (claim[14] if len(claim) > 14 else None) or record
        pointer = f"{pointer_value} " if pointer_value else ""
        lines.append(f"      source {source} {pointer}({confidence}, {method})".rstrip())
    sources = {c[2] for c in claims}
    lines.append("")
    lines.append(f"{len(claims)} claims from {len(sources)} source(s)")
    linked = _linked_people(conn, pid)
    if linked:
        lines.append("")
        lines.append("Same individual as")
        for other_id, other_name, method, confidence, count, link_source in linked:
            lines.append(f"      {other_name}  ({method}, {confidence})")
            lines.append(f"      person_id {other_id}  -  {count} claim(s)")
            lines.append(f"      source {link_source} [person_link]")
        lines.append("      run `genealogy person <person_id>` on a linked id to read its claims")
    return "\n".join(lines)


_LINKED_SQL = """
SELECT l.link_id,
       CASE WHEN l.person_a_id = ? THEN l.person_b_id ELSE l.person_a_id END AS other_id,
       p.canonical_name,
       l.method,
       l.confidence,
       l.source_id
FROM person_link l
LEFT JOIN person p
  ON p.person_id = CASE WHEN l.person_a_id = ? THEN l.person_b_id ELSE l.person_a_id END
WHERE l.person_a_id = ? OR l.person_b_id = ?
ORDER BY l.method, p.canonical_name
"""


def _linked_people(conn: duckdb.DuckDBPyConnection, person_id: str) -> list[tuple]:
    """Linked persons with their claim count, so the report shows where evidence accumulates."""
    rows = conn.execute(_LINKED_SQL, [person_id, person_id, person_id, person_id]).fetchall()
    out = []
    for _link_id, other_id, name, method, confidence, link_source in rows:
        count = conn.execute(
            "SELECT count(*) FROM assertion WHERE subject_id = ?", [other_id]
        ).fetchone()[0]
        out.append((other_id, name or "(unnamed)", method, confidence, count, link_source))
    return out


def list_people(conn: duckdb.DuckDBPyConnection) -> list[tuple]:
    """Every person, cheapest possible projection for the listing command."""
    return conn.execute(_PEOPLE_SQL).fetchall()
