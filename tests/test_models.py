"""Canonical models round-trip and reject unknown fields."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from genealogy.models import Assertion, Person


def test_person_round_trips_through_json():
    person = Person(
        person_id="p_001",
        canonical_name="William Waugh",
        sex="M",
        birth_date="ABT 1775",
    )
    restored = Person.model_validate_json(person.model_dump_json())
    assert restored.canonical_name == "William Waugh"
    assert restored.death_date is None


def test_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        Person(person_id="p_002", canonical_name="X", favourite_colour="blue")


def test_assertion_keeps_its_pointer():
    assertion = Assertion(
        assertion_id="a000057",
        subject_id="p_001",
        predicate="event.date",
        object_id="e000054",
        source_id="blomdahl",
        source_record_id="@I3@ INDI",
        confidence="asserted",
        method="gedcom_import",
        created_at="2026-10-10T13:38:29",
    )
    assert assertion.source_record_id == "@I3@ INDI"
