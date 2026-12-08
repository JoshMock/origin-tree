"""GEDCOM -> canonical tables, with an assertion per fact.

The rule this module exists to enforce: a GEDCOM line never lands in the database as a line. Every
fact becomes a row in ``person``, ``person_name``, ``event`` or ``assertion``, and every assertion
names the GEDCOM record it came from. A fact whose only source is a GEDCOM record is visibly
unsourced rather than silently trusted  -  that is the product claim, and it falls out of the schema
instead of being a rule someone remembers to apply.

Two decisions worth knowing:

**Unknown event types are kept.** The spike's worst bug was dropping ``1 EVEN`` / ``2 TYPE ...``
records, which is how Ancestry exports carry custom events  -  and in the demo file the dropped event
was the one that pointed at a newspaper. Any ``EVEN`` record becomes an event whose ``type`` is the
``TYPE`` value, or ``"Other"`` when absent. Nothing is discarded.

**Ids are content hashes.** Re-running an import produces the same ids, so a rebuilt database is
comparison. ``assertion_id`` hashes (subject, predicate, object, source) as first written - the
spike's sequential ids broke as soon as the load order changed. The "as first written" matters:
``genealogy accept-lead`` and ``reject-lead`` rewrite an assertion's predicate and keep the id, so
re-running the writer collides with the reviewed row instead of recreating a claim a human has
already judged.

An event's ``source_id`` lives on the assertion that links the person to it, because ``Event``  -  like
``Person``  -  is a derived entity with no single owner. That is a deliberate design choice, not a gap:
provenance belongs on the assertion so that a second dataset describing the same person adds evidence
rather than fighting over who owns the row. See decision 8 in the plan.

Known v0 limitation: ``person_id`` is hashed from ``(source, local record id)``, so the same person in
two datasets gets two ids until identity resolution exists. Source-scoped ids are honest for a
single-source import; they are not yet a merge story.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .dates import parse_gedcom_date
from .gedcom import Node, records

#: Event tags with a known meaning. Anything else arriving as ``EVEN`` keeps its own type text.
EVENT_TAGS = {
    "BIRT": "Birth",
    "DEAT": "Death",
    "BURI": "Burial",
    "MARR": "Marriage",
    "DIV": "Divorce",
    "CHR": "Christening",
    "BAPM": "Baptism",
    "CENS": "Census",
    "EMIG": "Emigration",
    "IMMI": "Immigration",
    "RESI": "Residence",
    "OCCU": "Occupation",
    "PROB": "Probate",
    "WILL": "Will",
}

#: Tags whose value is a pointer to another record rather than text we keep.
#: ``SOUR`` is deliberately absent: a citation is evidence, so it becomes a
#: ``citation`` row instead of being dropped. ``NOTE``/``OBJE`` stay skipped for
#: now - a note is prose and a media link is not yet modelled.
SKIP_TAGS = {"NOTE", "OBJE", "CHAN", "RIN", "_UID"}


def _hash(*parts: object) -> str:
    """Stable short id from the parts. Truncated sha256, hex."""
    digest = hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return digest[:16]


@dataclass
class IngestResult:
    """Rows produced by one file, ready to insert."""

    people: list[dict] = field(default_factory=list)
    names: list[dict] = field(default_factory=list)
    places: list[dict] = field(default_factory=list)
    #: External artifacts a reader can open (newspaper pages, books). GEDCOM
    #: blocks are not these - they go in ``source_records`` below.
    records: list[dict] = field(default_factory=list)
    source_records: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    participations: list[dict] = field(default_factory=list)
    relationships: list[dict] = field(default_factory=list)
    identifiers: list[dict] = field(default_factory=list)
    # Place identifiers are separate from person ones because they attach to a
    # different table; both ride on the result so an adapter never writes tables itself.
    place_identifiers: list[dict] = field(default_factory=list)
    assertions: list[dict] = field(default_factory=list)
    #: Citation edges: which source block supports which assertion, and where in it.
    citations: list[dict] = field(default_factory=list)
    #: Events whose ``DATE`` value the parser did not recognise. The raw text stays on the
    #: event row flagged ``date_precision="unparsed"``; this list lets the CLI report the
    #: count, so an unsupported form is visible rather than discovered later.
    unparsed_dates: list[dict] = field(default_factory=list)
    skipped_tags: dict[str, int] = field(default_factory=dict)
    #: Level-0 records read and not turned into rows, counted by tag.
    skipped_records: dict[str, int] = field(default_factory=dict)
    skipped: list[dict] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        return {
            "people": len(self.people),
            "names": len(self.names),
            "places": len(self.places),
            "records": len(self.records),
            "source_records": len(self.source_records),
            "events": len(self.events),
            "participations": len(self.participations),
            "relationships": len(self.relationships),
            "identifiers": len(self.identifiers),
            "place_identifiers": len(self.place_identifiers),
            "assertions": len(self.assertions),
            "citations": len(self.citations),
        }


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _place_id(name: str) -> str:
    return _hash("place", name.strip().lower())


def _event_type(node: Node) -> str:
    """The event's human type. ``EVEN`` reads its ``TYPE`` child; known tags map; else the tag."""
    if node.tag == "EVEN":
        type_node = node.child("TYPE")
        return type_node.value.strip() if type_node and type_node.value.strip() else "Other"
    return EVENT_TAGS.get(node.tag, node.tag)


def _source_record_row(record: Node, xref: str, source_id: str, kind: str, title: str) -> dict:
    """One GEDCOM block as a source record, its pointer and text intact.

    ``record_url`` stays None: a block inside a local file has no address, and a
    synthetic ``gedcom://`` URL would resolve to nothing. ``record_text`` keeps
    the block's raw lines so "what did this record contain" is answerable from
    the database instead of by re-parsing the file.
    """
    return {
        "source_record_id": _hash("source_record", source_id, xref),
        "source_id": source_id,
        "record_kind": kind,
        "record_key": xref,
        "title": title,
        "record_url": None,
        "record_text": record.text,
    }


def _canonical_name(raw: str) -> str:
    """A display form of a GEDCOM ``NAME`` value: delimiters out, spacing collapsed.

    GEDCOM marks the surname boundary with slashes - ``Joshua Thomas /Mock/`` - and that
    markup is evidence, not part of the name. The raw value stays in ``person_name.name``;
    this is only the human-readable form stored in ``person.canonical_name``.
    """
    return " ".join(raw.replace("/", " ").split())


def _sour_title(record: Node, xref: str) -> str:
    """A SOUR block's label: its ``TITL`` when stated, else its pointer."""
    title = record.child("TITL")
    if title and title.value.strip():
        return title.value.strip()
    return f"{xref} SOUR"


def _citation_row(assertion_id: str, source_record_id: str, sour: Node) -> dict:
    """One citation edge: this assertion, that source block, and where inside it.

    ``PAGE`` is GEDCOM's pointer into the source and ``QUAY`` its 0-3 quality;
    both are optional because plenty of files cite a source without either.
    ``TEXT`` is the quoted excerpt when the file carries one, kept so a report can
    show the sentence the claim rests on without re-reading the file.
    """
    page = sour.child("PAGE")
    page_value = page.value.strip() if page and page.value.strip() else None
    quality = sour.child("QUAY")
    data = sour.child("DATA")
    text = data.child("TEXT") if data else None
    text_value = text.value.strip() if text and text.value.strip() else None
    return {
        "citation_id": _hash("citation", assertion_id, source_record_id, page_value or ""),
        "assertion_id": assertion_id,
        "source_record_id": source_record_id,
        "page": page_value,
        "quality": quality.value.strip() if quality and quality.value.strip() else None,
        "text": text_value,
    }


def _citations_for(
    node: Node,
    assertion_ids: list[str],
    sour_records: dict[str, str],
    source_id: str,
    result: IngestResult,
) -> None:
    """Attach every ``SOUR`` child of ``node`` to the assertions it produced.

    A ``SOUR`` under an ``INDI``/``FAM`` block cites the whole record; one under a
    ``NAME`` or event cites just that fact. Either way the pointer names a level-0
    ``SOUR`` block, whose row already carries the raw title text. A citation with
    no resolvable pointer (an inline structure) gets its own row keyed by the
    citation text, so an unusual file loses nothing.
    """
    if not assertion_ids:
        return
    for sour in node.all_children("SOUR"):
        pointer = sour.line.pointer
        source_record_id = sour_records.get(pointer) if pointer else None
        if source_record_id is None:
            # Inline citations have no xref, so synthesize one from the content
            # to avoid collisions when two inline citations exist in the file.
            inline_xref = f"inline:{_hash(sour.text)}"
            inline = _source_record_row(
                sour, inline_xref, source_id, "gedcom_source_inline", "(inline citation)"
            )
            result.source_records.append(inline)
            source_record_id = inline["source_record_id"]
        for assertion_id in assertion_ids:
            result.citations.append(_citation_row(assertion_id, source_record_id, sour))


def _person_events(record: Node) -> list[Node]:
    """Every direct child that describes an event, known tag or not."""
    events = []
    for node in record.children:
        if node.tag in SKIP_TAGS:
            continue
        if node.tag == "EVEN" or node.tag in EVENT_TAGS:
            events.append(node)
    return events


def _name_rows(
    record: Node,
    person_id: str,
    source_id: str,
    source_record_id: str,
    sour_records: dict[str, str],
    result: IngestResult,
) -> list[str]:
    """Names, each with an assertion, and a citation for any ``SOUR`` on the name."""
    assertion_ids = []
    for name_node in record.all_children("NAME"):
        raw = name_node.value.strip()
        given = name_node.child("GIVN")
        surname = name_node.child("SURN")
        result.names.append(
            {
                "person_id": person_id,
                "name": raw,
                "given": given.value.strip() if given else None,
                "surname": surname.value.strip() if surname else None,
                "source_id": source_id,
            }
        )
        # object_id carries the name text, not a row id: ``person_name`` has no id column, and a
        # claim about a value is closer to the assertion model than a claim about a row.
        assertion = _assertion(
            person_id, "has_name", raw, source_id, source_record_id, "gedcom_import"
        )
        result.assertions.append(assertion)
        assertion_ids.append(assertion["assertion_id"])
        _citations_for(name_node, [assertion["assertion_id"]], sour_records, source_id, result)
    return assertion_ids


def _event_rows(
    record: Node,
    person_id: str,
    source_id: str,
    source_record_id: str,
    sour_records: dict[str, str],
    result: IngestResult,
) -> list[str]:
    """Events, each with an assertion, and a citation for any ``SOUR`` on the event."""
    assertion_ids = []
    for event_node in _person_events(record):
        event_type = _event_type(event_node)
        date = event_node.child("DATE")
        parsed = parse_gedcom_date(date.value) if date and date.value.strip() else None
        place = event_node.child("PLAC")
        place_id = None
        if place and place.value.strip():
            place_name = place.value.strip()
            place_id = _place_id(place_name)
            if not any(p["place_id"] == place_id for p in result.places):
                result.places.append({"place_id": place_id, "name": place_name})

        event_id = _hash("event", person_id, event_type, date.value if date else "", place_id or "")
        result.events.append(
            {
                "event_id": event_id,
                "type": event_type,
                "date_start": parsed.start if parsed else None,
                "date_end": parsed.end if parsed else None,
                "date_precision": parsed.precision if parsed else None,
                "place_id": place_id,
            }
        )
        if parsed and parsed.precision == "unparsed":
            result.unparsed_dates.append({"event_id": event_id, "value": parsed.raw})
        result.participations.append(
            {"event_id": event_id, "person_id": person_id, "role": "principal"}
        )
        assertion = _assertion(
            person_id,
            "has_event",
            event_id,
            source_id,
            source_record_id,
            "gedcom_import",
        )
        result.assertions.append(assertion)
        assertion_ids.append(assertion["assertion_id"])
        _citations_for(event_node, [assertion["assertion_id"]], sour_records, source_id, result)
    return assertion_ids


def _assertion(
    subject: str,
    predicate: str,
    obj: str,
    source_id: str,
    record_id: str | None,
    method: str,
) -> dict:
    return {
        "assertion_id": _hash(subject, predicate, obj, source_id),
        "subject_id": subject,
        "predicate": predicate,
        "object_id": obj,
        "source_id": source_id,
        "source_record_id": record_id,
        "confidence": "asserted",
        "method": method,
        "created_at": _now(),
    }


def _note_skipped(node: Node, result: IngestResult) -> None:
    for child in node.children:
        if child.tag in SKIP_TAGS:
            result.skipped_tags[child.tag] = result.skipped_tags.get(child.tag, 0) + 1


def _family_rows(
    record: Node,
    source_id: str,
    source_record_id: str,
    people: set[str],
    sour_records: dict[str, str],
    result: IngestResult,
) -> None:
    """Spouse and parent-child edges of one ``FAM`` block, each with an assertion.

    A ``HUSB``/``WIFE`` pair yields ``spouse`` in both directions, so a lookup by either
    person finds it. Each ``CHIL`` yields ``father``/``mother`` edges from the child to
    the ``HUSB``/``WIFE``. Every edge's assertion names the ``FAM`` block it came from.
    A pointer to an ``INDI`` the file does not contain is recorded in ``result.skipped``.
    """

    def members(tag: str) -> list[str]:
        found = []
        for node in record.all_children(tag):
            pid = _hash("person", source_id, node.value.strip())
            if pid in people:
                found.append(pid)
            else:
                result.skipped.append(
                    {"record": "FAM", "reason": f"{tag} points at unknown {node.value.strip()}"}
                )
        return found

    husbands, wives, children = members("HUSB"), members("WIFE"), members("CHIL")
    edges = [(h, "spouse", w) for h in husbands for w in wives]
    edges += [(w, "spouse", h) for h in husbands for w in wives]
    for child in children:
        edges += [(child, "father", h) for h in husbands]
        edges += [(child, "mother", w) for w in wives]
    assertion_ids = []
    for subject, predicate, obj in edges:
        result.relationships.append(
            {
                "subject_id": subject,
                "predicate": predicate,
                "object_id": obj,
                "valid_from": "",
                "valid_to": "",
                "source_id": source_id,
            }
        )
        assertion = _assertion(
            subject, predicate, obj, source_id, source_record_id, "gedcom_import"
        )
        result.assertions.append(assertion)
        assertion_ids.append(assertion["assertion_id"])
    _citations_for(record, assertion_ids, sour_records, source_id, result)


def ingest_file(path: str | Path, source_id: str) -> IngestResult:
    """Read a GEDCOM file and return canonical rows. No database access.

    Every ``INDI`` and ``FAM`` block becomes a ``source_record`` row, so an
    assertion's pointer resolves to a row that carries the block's text. Each
    ``FAM`` block also yields ``relationship`` rows (see :func:`_family_rows`) whose
    assertions point at that block. Other level-0 tags (``HEAD``, ``TRLR``,
    ``SUBM``...) are not units of evidence and get no row, but each is counted in
    ``result.skipped_records`` so the drop is measured rather than assumed.
    """
    result = IngestResult()
    all_records = records(path)

    # First pass: level-0 ``SOUR`` blocks become rows so that a pointer from a
    # citation resolves to real text. A ``SOUR`` block without an xref cannot be
    # pointed at, so it is not recorded.
    sour_records: dict[str, str] = {}
    for record in all_records:
        _note_skipped(record, result)
        if record.tag not in ("INDI", "FAM", "SOUR"):
            result.skipped_records[record.tag] = result.skipped_records.get(record.tag, 0) + 1
        if record.tag != "SOUR":
            continue
        xref = record.line.xref
        if not xref:
            continue
        title = _sour_title(record, xref)
        source_record = _source_record_row(record, xref, source_id, "gedcom_source", title)
        result.source_records.append(source_record)
        sour_records[xref] = source_record["source_record_id"]

    # Second pass: ``INDI`` and ``FAM`` blocks, with their citations attached.
    # ``FAM`` edges wait until every person id is known, whatever order the file uses.
    families: list[tuple[Node, str]] = []
    for record in all_records:
        if record.tag not in ("INDI", "FAM"):
            continue
        xref = record.line.xref
        if not xref:
            result.skipped.append({"record": record.tag, "reason": "missing xref"})
            continue
        kind = "gedcom_individual" if record.tag == "INDI" else "gedcom_family"
        source_record = _source_record_row(record, xref, source_id, kind, f"{xref} {record.tag}")
        result.source_records.append(source_record)
        if record.tag == "FAM":
            families.append((record, source_record["source_record_id"]))
            continue
        person_id = _hash("person", source_id, xref)
        name_node = record.child("NAME")
        canonical = _canonical_name(name_node.value) if name_node else "(unnamed)"
        sex = record.child("SEX")
        birth = next((e for e in _person_events(record) if _event_type(e) == "Birth"), None)
        death = next((e for e in _person_events(record) if _event_type(e) == "Death"), None)
        birth_date = birth.child("DATE") if birth else None
        death_date = death.child("DATE") if death else None
        result.people.append(
            {
                "person_id": person_id,
                "canonical_name": canonical,
                "sex": sex.value.strip() if sex else None,
                "birth_date": birth_date.value.strip()
                if birth_date and birth_date.value.strip()
                else None,
                "death_date": death_date.value.strip()
                if death_date and death_date.value.strip()
                else None,
            }
        )
        _name_rows(
            record, person_id, source_id, source_record["source_record_id"], sour_records, result
        )
        _event_rows(
            record, person_id, source_id, source_record["source_record_id"], sour_records, result
        )
    people = {p["person_id"] for p in result.people}
    for record, source_record_id in families:
        _family_rows(record, source_id, source_record_id, people, sour_records, result)
    return result


def insert(conn, result: IngestResult, source_id: str) -> None:
    """Insert the rows. Assumes the canonical schema is already applied."""
    tables = {
        "person": result.people,
        "person_name": result.names,
        "place": result.places,
        "record": result.records,
        "source_record": result.source_records,
        "event": result.events,
        "participation": result.participations,
        "relationship": result.relationships,
        "person_identifier": result.identifiers,
        "place_identifier": result.place_identifiers,
        "assertion": result.assertions,
        "citation": result.citations,
    }
    for table, rows in tables.items():
        for row in rows:
            columns = ", ".join(f'"{c}"' for c in row)
            placeholders = ", ".join("?" for _ in row)
            # ON CONFLICT DO NOTHING makes a re-run a no-op instead of a silent
            # duplication. The tables carry primary keys from schema.PRIMARY_KEYS;
            # without one there is no conflict to detect and this clause would do
            # nothing at all, which is why the keys are declared rather than hoped for.
            # SQL_SCHEMA_IDENTIFIERS: table comes from the tables dict keys (canonical schema), columns come from row dict keys (also schema-derived)
            conn.execute(
                f'INSERT INTO "{table}" ({columns}) VALUES ({placeholders}) ON CONFLICT DO NOTHING',
                list(row.values()),
            )
