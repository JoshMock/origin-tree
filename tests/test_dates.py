"""GEDCOM date parsing: the common forms to ISO-ish, the rest flagged not guessed."""

from __future__ import annotations

import pytest

from genealogy.dates import parse_gedcom_date

#: (raw value, expected start, expected end, expected precision). The forms the
#: issue names, plus the ISO-ish shapes a personal file already contains.
SIMPLE = [
    ("17 MAY 1922", "1922-05-17", None, "day"),
    ("25 Mar 1926", "1926-03-25", None, "day"),
    ("Jul 1984", "1984-07", None, "month"),
    ("1909", "1909", None, "year"),
    ("1922-05-17", "1922-05-17", None, "day"),
]


@pytest.mark.parametrize("raw,start,end,precision", SIMPLE)
def test_simple_dates_become_iso(raw, start, end, precision):
    parsed = parse_gedcom_date(raw)
    assert parsed.start == start
    assert parsed.end == end
    assert parsed.precision == precision
    assert parsed.raw == raw


def test_lowercase_month_still_parses():
    assert parse_gedcom_date("17 may 1922").start == "1922-05-17"


@pytest.mark.parametrize(
    "raw,start,precision",
    [
        ("abt 1909", "1909", "about"),
        ("bef 1900", "1900", "before"),
        ("aft 1900", "1900", "after"),
        ("cal 1900", "1900", "calculated"),
        ("est 1900", "1900", "estimated"),
    ],
)
def test_gedcom_qualifiers_are_flagged(raw, start, precision):
    parsed = parse_gedcom_date(raw)
    assert parsed.start == start
    assert parsed.precision == precision


@pytest.mark.parametrize(
    "raw,start,end",
    [
        ("1877-1881", "1877", "1881"),
        ("2016-2020", "2016", "2020"),
        ("BET 1850 AND 1860", "1850", "1860"),
        ("FROM 1830 TO 1840", "1830", "1840"),
    ],
)
def test_ranges_keep_both_ends(raw, start, end):
    parsed = parse_gedcom_date(raw)
    assert parsed.start == start
    assert parsed.end == end
    assert parsed.precision == "range"


def test_open_ended_period():
    assert parse_gedcom_date("FROM 1830").start == "1830"
    assert parse_gedcom_date("FROM 1830").end is None
    assert parse_gedcom_date("TO 1840").start is None
    assert parse_gedcom_date("TO 1840").end == "1840"


def test_dual_year_is_a_range():
    assert parse_gedcom_date("1699/1700").start == "1699"
    assert parse_gedcom_date("1699/1700").end == "1700"
    # A two-digit second year stays in the first year's century.
    assert parse_gedcom_date("1642/43").start == "1642"
    assert parse_gedcom_date("1642/43").end == "1643"


def test_iso_range_is_not_mistaken_for_a_single_date():
    """1922-05-17 is one day; 1877-1881 is two years."""
    assert parse_gedcom_date("1922-05-17").precision == "day"
    assert parse_gedcom_date("1877-1881").precision == "range"


@pytest.mark.parametrize(
    "raw",
    [
        "@#DJULIAN@ 1 JAN 1700",  # calendar escape
        "INT 1 JAN 1700 (from a will)",
        "(no date recorded)",
        "32 JAN 1900",  # impossible day
        "sometime in the spring",
    ],
)
def test_unsupported_forms_are_preserved_raw_and_flagged(raw):
    parsed = parse_gedcom_date(raw)
    assert parsed.precision == "unparsed"
    assert parsed.start == raw, "an unknown form must not be dropped"
    assert parsed.end is None


def test_empty_value_is_not_a_date():
    parsed = parse_gedcom_date("")
    assert parsed.start is None
    assert parsed.precision == "unparsed"
