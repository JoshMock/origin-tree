"""Parsing GEDCOM lines into a tree."""

from __future__ import annotations

from pathlib import Path

import pytest

from genealogy.gedcom import parse, records

FIXTURE = Path(__file__).parent / "fixtures" / "sample.ged"


def test_records_are_level_zero():
    roots = parse(FIXTURE)
    tags = [r.tag for r in roots]
    assert tags == ["HEAD", "INDI", "INDI", "FAM", "TRLR"]


def test_individuals_have_nested_children():
    indi = records(FIXTURE, "INDI")[0]
    assert indi.line.xref == "@I1@"
    name = indi.child("NAME")
    assert name is not None
    assert name.value == "John /Doe/"
    assert name.child("GIVN").value == "John"
    assert name.child("SURN").value == "Doe"


def test_unknown_events_are_kept_not_dropped():
    """The spike's bug: `1 EVEN` / `2 TYPE ...` vanished. It must survive parsing."""
    indi = records(FIXTURE, "INDI")[0]
    evens = indi.all_children("EVEN")
    assert len(evens) == 1
    assert evens[0].child("TYPE").value == "Enslavement Article for Runaway/Fugitive"
    assert evens[0].child("DATE").value == "21 MAR 1820"


def test_deeply_nested_line_finds_its_parent():
    roots = parse(FIXTURE)
    head = roots[0]
    gedc = head.child("GEDC")
    assert gedc is not None
    assert gedc.child("VERS").value == "5.5.1"


def test_blank_lines_are_ignored(tmp_path):
    path = tmp_path / "blank.ged"
    path.write_text("0 HEAD\n\n0 TRLR\n", encoding="utf-8")
    assert [r.tag for r in parse(path)] == ["HEAD", "TRLR"]


def test_a_skipped_level_attaches_to_the_nearest_parent(tmp_path):
    """GEDCOM says levels increase by one; real files sometimes skip one. Recover, don't crash."""
    path = tmp_path / "skipped.ged"
    path.write_text("0 HEAD\n2 ORPHAN value\n", encoding="utf-8")
    roots = parse(path)
    assert len(roots) == 1
    assert roots[0].tag == "HEAD"
    assert roots[0].child("ORPHAN").value == "value"


def test_a_level_with_no_parent_is_an_error(tmp_path):
    path = tmp_path / "bad.ged"
    path.write_text("2 ORPHAN value\n", encoding="utf-8")
    with pytest.raises(ValueError, match="has no parent"):
        parse(path)
