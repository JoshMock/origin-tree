"""Canonical schema v0, authored as Pydantic models.

Mirrors the canonical tables in ``genealogy/architecture/canonical-schema.md``.
Dates are strings on purpose: GEDCOM dates are fuzzy ("ABT 1820", "BET 1850 AND
1860"), and parsing them is its own task with its own failure modes. Storing the
original text keeps the evidence intact until the parser exists.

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
    canonical_name: str = Field(description="Display name; per-record spellings live in PersonName.")
    sex: str | None = Field(default=None, description="GEDCOM-style sex code: M, F, U.")
    birth_date: str | None = Field(default=None, description="Original text as recorded, e.g. '23 FEB 1886'.")
    death_date: str | None = None


class PersonName(BaseModel):
    """One recorded spelling of a person's name, with the window it was used."""

    model_config = ConfigDict(extra="forbid")

    person_id: str
    name: str
    given: str | None = None
    surname: str | None = None
    prefix: str | None = None
    suffix: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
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
    """Something that happened. Custom GEDCOM event types land here as ``type``."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    type: str = Field(description="GEDCOM tag or custom type text, e.g. BIRT, MARR, 'Enslavement Article'.")
    date_start: str | None = None
    date_end: str | None = None
    place_id: str | None = None


class Participation(BaseModel):
    """A person's role in an event."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    person_id: str
    role: str = Field(description="GEDCOM role, e.g. principal, witness, officiant.")


class Relationship(BaseModel):
    """The working graph edge, derived from assertions."""

    model_config = ConfigDict(extra="forbid")

    subject_id: str
    predicate: str
    object_id: str
    valid_from: str | None = None
    valid_to: str | None = None
    source_id: str


class Assertion(BaseModel):
    """An evidence-backed claim. The unit the report cites."""

    model_config = ConfigDict(extra="forbid")

    assertion_id: str = Field(description="Content hash over (subject, predicate, object, source).")
    subject_id: str
    predicate: str
    object_id: str
    source_id: str
    source_record_id: str | None = Field(default=None, description="Pointer into the source: GEDCOM record id, page number, API id.")
    confidence: str = Field(description="asserted, inferred, or conflicting.")
    method: str = Field(description="How the claim was produced, e.g. gedcom_import.")
    created_at: str


class PersonLink(BaseModel):
    """An explicit claim that two person ids denote the same individual.

    v0 carries curated links only: a person (or a later pipeline) asserts the
    equivalence and the row records who asserted it. No matching algorithm runs
    here — identity-resolution thresholds are a deliberate human decision, not a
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
    source_record_id: str | None = Field(default=None, description="Optional pointer into the asserting source.")
    created_at: str


#: Canonical tables in dependency-free order. ``schema.py`` turns this into DDL.
TABLES: tuple[tuple[str, type[BaseModel]], ...] = (
    ("person", Person),
    ("person_link", PersonLink),
    ("person_name", PersonName),
    ("place", Place),
    ("event", Event),
    ("participation", Participation),
    ("relationship", Relationship),
    ("assertion", Assertion),
)
