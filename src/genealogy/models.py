"""Canonical schema v0, authored as Pydantic models.

Mirrors the canonical tables in ``genealogy/architecture/canonical-schema.md``.
``Event.date_start`` / ``date_end`` are ISO-ish strings (``YYYY``, ``YYYY-MM``,
``YYYY-MM-DD``) and ``Event.date_precision`` records how complete the source form was;
``Person.birth_date`` / ``death_date`` stay the original text, because a person's row is
an assembly of claims rather than a parsed fact. See :mod:`genealogy.dates`.

``Person`` and ``Event`` are deliberately *derived*: they carry no ``source_id``
and no single owner. A person is an assembly of assertions about them, so the
same person described by two datasets accumulates evidence instead of being
claimed by whichever source loaded first. Provenance lives on ``Assertion``
(plus ``PersonName`` and ``Relationship``, themselves derived from assertions),
and "where did this come from?" is answered by joining through the assertion
table. See decision 8 in the plan.

``schema.py`` generates SQL DDL from these models and a test asserts the two
cannot drift.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Person(BaseModel):
    """A person as a whole, independent of any single record's spelling."""

    model_config = ConfigDict(extra="forbid")

    person_id: str = Field(description="Stable identifier; content-hashed in task 1.3.")
    canonical_name: str = Field(
        description="Display name; per-record spellings live in PersonName."
    )
    sex: str | None = Field(default=None, description="GEDCOM-style sex code: M, F, U.")
    birth_date: str | None = Field(
        default=None, description="Original text as recorded, e.g. '23 FEB 1886'."
    )
    death_date: str | None = None


class PersonName(BaseModel):
    """One recorded spelling of a person's name, with the window it was used.

    ``valid_from`` / ``valid_to`` are part of the primary key, so they cannot be
    null. An empty string means "unknown or unbounded window" - it is a real
    value, not a missing one. Two records of the same name in different windows
    are two claims and must not collapse into one.
    """

    model_config = ConfigDict(extra="forbid")

    person_id: str
    name: str
    given: str | None = None
    surname: str | None = None
    prefix: str | None = None
    suffix: str | None = None
    valid_from: str = ""
    valid_to: str = ""
    source_id: str


class Place(BaseModel):
    """A place that can change name and administrative parent over time."""

    model_config = ConfigDict(extra="forbid")

    place_id: str
    name: str
    latitude: float | None = None
    longitude: float | None = None
    parent_place_id: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None


class Event(BaseModel):
    """Something that happened. Custom GEDCOM event types land here as ``type``.

    ``date_start`` / ``date_end`` are ISO-ish (``YYYY``, ``YYYY-MM``, ``YYYY-MM-DD``)
    when the parser recognised the form, and the raw text when it did not. ``date_precision``
    says which: ``day``, ``month``, ``year``, ``range``, ``about``, ``calculated``,
    ``estimated``, ``before``, ``after`` or ``unparsed``. An unparsed form is kept verbatim
    in ``date_start`` and flagged, never silently read as ISO.
    """

    model_config = ConfigDict(extra="forbid")

    event_id: str
    type: str = Field(
        description="GEDCOM tag or custom type text, e.g. BIRT, MARR, 'Enslavement Article'."
    )
    date_start: str | None = None
    date_end: str | None = None
    date_precision: str | None = Field(
        default=None,
        description=(
            "How the date was recorded: day, month, year, range, or a qualifier "
            "(about, calculated, estimated, before, after), or unparsed."
        ),
    )
    place_id: str | None = None


class Participation(BaseModel):
    """A person's role in an event."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    person_id: str
    role: str = Field(description="GEDCOM role, e.g. principal, witness, officiant.")


class Relationship(BaseModel):
    """The working graph edge, derived from assertions.

    The window is part of the key: the same pair of people can hold the same
    relationship in different periods (a marriage that ended and was resumed, a
    guardianship that lapsed), and those are separate edges. Empty string means
    "unknown or unbounded", the same convention as :class:`PersonName`.
    """

    model_config = ConfigDict(extra="forbid")

    subject_id: str
    predicate: str
    object_id: str
    valid_from: str = ""
    valid_to: str = ""
    source_id: str


class Assertion(BaseModel):
    """An evidence-backed claim. The unit the report cites."""

    model_config = ConfigDict(extra="forbid")

    assertion_id: str = Field(
        description=(
            "Content hash over (subject, predicate, object, source) as first written. "
            "A review rewrites the predicate and keeps this id, so the writer's next "
            "run collides instead of recreating a claim a human already judged."
        )
    )
    subject_id: str
    predicate: str
    object_id: str
    source_id: str
    source_record_id: str | None = Field(
        default=None, description="Pointer into the source: GEDCOM record id, page number, API id."
    )
    confidence: str = Field(description="asserted, inferred, or conflicting.")
    method: str = Field(description="How the claim was produced, e.g. gedcom_import.")
    created_at: str


class PersonLink(BaseModel):
    """An explicit claim that two person ids denote the same individual.

    v0 carries curated links only: a person (or a later pipeline) asserts the
    equivalence and the row records who asserted it. No matching algorithm runs
    here  -  identity-resolution thresholds are a deliberate human decision, not a
    default. Pairs are stored in ascending id order so one link cannot be
    recorded twice in mirror image.
    """

    model_config = ConfigDict(extra="forbid")

    link_id: str = Field(description="Content hash over (person_a, person_b, source).")
    person_a_id: str
    person_b_id: str
    method: str = Field(description="How the equivalence was established, e.g. manual_curated.")
    confidence: str = Field(description="asserted, inferred, or conflicting.")
    source_id: str = Field(description="Who asserts the link: a curator or a dataset.")
    source_record_id: str | None = Field(
        default=None, description="Optional pointer into the asserting source."
    )
    created_at: str


class PersonIdentifier(BaseModel):
    """An external identifier hanging off a local person.

    The architecture is explicit that a vendor id is never the primary key: the
    local ``person_id`` stays, and identifiers attach to it. That is what lets a
    GEDCOM person and a Wikidata entity be recognised as the same individual
    without either system owning the row.

    ``scheme`` names the identifier system (``wikidata``, ``familysearch``,
    ``loc``, ``viaf``). Whether a scheme is safe to match on globally is not
    decided here  -  it is declared in the join recipe, because GEDCOM xrefs are
    source-scoped and two files both containing ``@I1@`` are not the same person.
    """

    model_config = ConfigDict(extra="forbid")

    person_id: str
    scheme: str = Field(description="Identifier system, e.g. wikidata, familysearch, loc, viaf.")
    value: str = Field(description="The identifier itself, e.g. Q42.")
    source_id: str = Field(description="Which source asserted this identifier.")
    created_at: str


class Record(BaseModel):
    """A source artifact that can hold a mention.

    A record is a claim about an artifact: a newspaper page, a book, an archival
    description, anything a search returns. The record_kind column distinguishes
    the kind. A mention is a claim about a record, not a claim the person did
    anything. The record row carries the URL and the source's own identifier so
    a reader can verify the mention without re-fetching the collection.
    """

    model_config = ConfigDict(extra="forbid")

    record_id: str = Field(description="Content hash over (source_id, record_key).")
    source_id: str
    record_kind: str = Field(description="newspaper_page, book, archival_description, ...")
    record_url: str = Field(description="URL to the record; clickable citation target.")
    title: str = Field(description="Title as the source records it.")
    record_date: str | None = Field(
        default=None, description="ISO date when known; for a newspaper page it is the issue date."
    )
    snippet: str | None = Field(
        default=None,
        description="OCR snippet or description excerpt with [[tag]] markers around the matched words.",
    )
    image_url: str | None = None
    record_key: str = Field(description="The source's own identifier; stable join key.")


class SourceRecord(BaseModel):
    """A raw unit inside a source file that an assertion points at.

    Deliberately separate from :class:`Record`. A ``Record`` is an external
    artifact a reader can open - a newspaper page, a book, an archival
    description - and its URL is the clickable citation. A ``SourceRecord`` is
    the unit a *local* file asserts from: one GEDCOM ``INDI`` or ``FAM`` block,
    identified by the file's own pointer and carrying the block's text. Keeping
    the two apart means a GEDCOM block never has to invent a URL, while a
    newspaper page never loses one.

    ``record_url`` is nullable on purpose: a block inside a file on disk has no
    address, and a synthetic ``gedcom://`` URL would be a link that resolves to
    nothing. A future source type that does have a per-unit URL can fill it.
    """

    model_config = ConfigDict(extra="forbid")

    source_record_id: str = Field(description="Content hash over (source_id, record_key).")
    source_id: str = Field(description="The source file this block belongs to.")
    record_kind: str = Field(description="gedcom_individual or gedcom_family.")
    record_key: str = Field(description="The file's own pointer, e.g. @I1@.")
    title: str = Field(default="", description="Label as the source states it.")
    record_url: str | None = Field(
        default=None, description="Nullable: a block inside a local file has no URL."
    )
    record_text: str | None = Field(
        default=None,
        description="The block's raw lines, so its content survives without re-parsing.",
    )


class Citation(BaseModel):
    """One citation edge: an assertion, the source block it came from, and where in it.

    A citation is a *relationship*, not a property of an assertion. That is why it
    is its own table: the same claim ("born 1 Jan 1900") can be asserted once and
    cited by several records - a census, a death certificate, a family bible - and
    a column on ``assertion`` would silently keep only one of them.

    ``source_record_id`` points at the level-0 ``SOUR`` block the file referenced,
    whose row carries the raw ``TITL``/``AUTH``/``PUBL`` text. ``page`` and
    ``quality`` are GEDCOM's ``PAGE`` and ``QUAY``; ``text`` is the quoted
    ``DATA``/``TEXT`` excerpt when the file provides one. All three are optional:
    a file may cite a source without saying which page, and many do.
    """

    model_config = ConfigDict(extra="forbid")

    citation_id: str = Field(
        description="Content hash over (assertion_id, source_record_id, page)."
    )
    assertion_id: str = Field(description="The claim being cited.")
    source_record_id: str = Field(description="The SOUR block row this citation points at.")
    page: str | None = Field(default=None, description="GEDCOM PAGE: where in the source.")
    quality: str | None = Field(default=None, description="GEDCOM QUAY: 0-3 as the file states it.")
    text: str | None = Field(
        default=None, description="Quoted excerpt from DATA/TEXT, when present."
    )


class MatchCandidate(BaseModel):
    """A proposed equivalence between two person ids, awaiting a human decision.

    Deliberately *not* a link. The architecture says the output of resolution is a
    candidate a person accepts or rejects, never an automatic merge, so this table
    and ``person_link`` are different things: candidates are machine output,
    links are human decisions.

    ``evidence`` is required rather than optional, so the schema itself refuses a
    candidate that cannot say why it exists.
    """

    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(description="Content hash over (left, right, recipe).")
    left_person_id: str
    right_person_id: str
    score: float = Field(
        description="1.0 for an exact identifier match; scored recipes land lower."
    )
    method: str = Field(description="How the candidate was produced, e.g. exact_identifier.")
    evidence: str = Field(
        description="Why these two look like one person. Required: no silent candidates."
    )
    recipe_id: str = Field(description="Which join recipe produced this, so it can be re-run.")
    decision: str = Field(
        description="pending, accepted, or rejected. Re-running the recipe never resurrects a decision."
    )
    created_at: str


class PlaceIdentifier(BaseModel):
    """An external identifier hanging off a local place.

    The same rule as ``PersonIdentifier``: the local ``place_id`` stays the primary
    key and the identifier attaches to it, so a Wikidata item and an
    OpenHistoricalMap element can both be recognised as the same place without either
    system owning the row. Before this table existed the only place a place's external
    id could appear was inside one of its assertions (``has_name``), which meant a
    place row could not state what it was known *as* - the gap decision 16 named.

    ``scheme`` names the identifier system (``wikidata``, ``openhistoricalmap``).
    Whether a scheme is safe to match on globally is not decided here: it is declared
    where a recipe consumes it.
    """

    model_config = ConfigDict(extra="forbid")

    place_id: str
    scheme: str = Field(description="Identifier system, e.g. wikidata, openhistoricalmap.")
    value: str = Field(
        description="The identifier itself: Q108438 for a Wikidata item, node/2124708242 for an OHM element."
    )
    source_id: str = Field(description="Which source asserted this identifier.")
    created_at: str


class PlaceLink(BaseModel):
    """An explicit claim that two place ids denote the same place.

    The mirror of ``PersonLink``, and the reason it exists: a GEDCOM place string
    ("Wilkes County, North Carolina") and a gazetteer entry (with coordinates and an
    id) currently sit in the database as two rows with nothing joining them. v0
    carries curated links only - a person asserts the equivalence and the row records
    who asserted it. No matching algorithm runs and no threshold is tuned here.
    """

    model_config = ConfigDict(extra="forbid")

    link_id: str = Field(description="Content hash over (place_a, place_b, source).")
    place_a_id: str
    place_b_id: str
    method: str = Field(description="How the equivalence was established, e.g. manual_curated.")
    confidence: str = Field(description="asserted, inferred, or conflicting.")
    source_id: str = Field(description="Who asserts the link: a curator or a dataset.")
    source_record_id: str | None = Field(
        default=None, description="Optional pointer into the asserting source."
    )
    created_at: str


class PlaceCandidate(BaseModel):
    """A proposed equivalence between two place ids, awaiting a human decision.

    Deliberately *not* a link, exactly as ``MatchCandidate`` is for people. It is a
    separate table rather than a generalisation of ``match_candidate`` because the two
    carry different columns (person ids versus place ids) and generalising would mean
    rewriting the shipped, reviewed person path; the asymmetry in the names is the
    price of not touching working code. If a third entity kind ever needs candidates,
    that is the moment to generalise.

    ``evidence`` is required rather than optional, so the schema itself refuses a
    candidate that cannot say why it exists.
    """

    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(description="Content hash over (left, right, recipe).")
    left_place_id: str
    right_place_id: str
    score: float = Field(
        description="1.0 for an exact identifier match; scored recipes land lower."
    )
    method: str = Field(description="How the candidate was produced, e.g. exact_identifier.")
    evidence: str = Field(
        description="Why these two look like one place. Required: no silent candidates."
    )
    recipe_id: str = Field(description="Which join recipe produced this, so it can be re-run.")
    decision: str = Field(
        description="pending, accepted, or rejected. Re-running the recipe never resurrects a decision."
    )
    created_at: str


#: Canonical tables in dependency-free order. ``schema.py`` turns this into DDL.
TABLES: tuple[tuple[str, type[BaseModel]], ...] = (
    ("person", Person),
    ("person_identifier", PersonIdentifier),
    ("person_link", PersonLink),
    ("match_candidate", MatchCandidate),
    ("person_name", PersonName),
    ("place", Place),
    ("record", Record),
    ("source_record", SourceRecord),
    ("citation", Citation),
    ("place_identifier", PlaceIdentifier),
    ("place_link", PlaceLink),
    ("place_candidate", PlaceCandidate),
    ("event", Event),
    ("participation", Participation),
    ("relationship", Relationship),
    ("assertion", Assertion),
)
