"""GEDCOM dates parsed into ISO-ish start/end, with unknown forms flagged, not guessed.

GEDCOM 5.5.1's ``DATE_VALUE`` grammar is broad: simple dates, approximated, calculated
and estimated dates, ranges, periods, dual years and calendar escapes. v0 parses the
forms a real personal file actually contains and returns everything else from
:func:`parse_gedcom_date` with ``precision="unparsed"`` and the raw text in ``start``.
An unsupported form is therefore preserved and flagged, never silently read as ISO and
never dropped.

Scope is the recommendation in the issue: support the common forms, flag the rest.
Chasing the full grammar would mean guessing at forms no catalogued source has produced,
and a guess stored as ISO is worse than an honest flag.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Three-letter GEDCOM month names, upper-cased.
_MONTHS = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}

#: A GEDCOM qualifier and the ``precision`` value it records.
_QUALIFIERS = {
    "ABT": "about",
    "CAL": "calculated",
    "EST": "estimated",
    "BEF": "before",
    "AFT": "after",
}

#: Every ``precision`` value :func:`parse_gedcom_date` can return. The schema reference
#: lists them for a reader, and ``check:date-precision-vocabulary`` keeps the two in step.
PRECISIONS = frozenset(
    {
        "day",
        "month",
        "year",
        "range",
        "about",
        "calculated",
        "estimated",
        "before",
        "after",
        "unparsed",
    }
)

_DAY_MONTH_YEAR_RE = re.compile(r"^(\d{1,2}) ([A-Z]{3})[A-Z]* (\d{3,4})$")
_MONTH_YEAR_RE = re.compile(r"^([A-Z]{3})[A-Z]* (\d{3,4})$")
_YEAR_RE = re.compile(r"^(\d{3,4})$")
_ISO_RE = re.compile(r"^(\d{4})-(\d{1,2})(?:-(\d{1,2}))?$")
_TWO_DIGIT_YEAR_RE = re.compile(r"^\d{2}$")


@dataclass(frozen=True)
class ParsedDate:
    """One GEDCOM date value, normalised where the form is known.

    ``start`` / ``end`` are ISO-ish (``YYYY``, ``YYYY-MM``, ``YYYY-MM-DD``) and ``None``
    when that end is open. ``precision`` is one of ``day``, ``month``, ``year``,
    ``range``, ``about``, ``calculated``, ``estimated``, ``before``, ``after`` or
    ``unparsed``. ``raw`` is the text as the file wrote it.
    """

    raw: str
    start: str | None
    end: str | None
    precision: str


def _single(text: str) -> tuple[str, str] | None:
    """Parse one simple date into ``(iso, precision)``, or None when unrecognised."""
    text = " ".join(text.upper().split())
    match = _ISO_RE.match(text)
    if match:
        year, month, day = match.group(1), int(match.group(2)), match.group(3)
        if not 1 <= month <= 12:
            return None
        if day is not None:
            if not 1 <= int(day) <= 31:
                return None
            return f"{year}-{month:02d}-{int(day):02d}", "day"
        return f"{year}-{month:02d}", "month"
    match = _DAY_MONTH_YEAR_RE.match(text)
    if match:
        day = int(match.group(1))
        month = _MONTHS.get(match.group(2))
        if month is None or not 1 <= day <= 31:
            return None
        return f"{match.group(3)}-{month:02d}-{day:02d}", "day"
    match = _MONTH_YEAR_RE.match(text)
    if match:
        month = _MONTHS.get(match.group(1))
        if month is None:
            return None
        return f"{match.group(2)}-{month:02d}", "month"
    match = _YEAR_RE.match(text)
    if match:
        return match.group(1), "year"
    return None


def parse_gedcom_date(value: str | None) -> ParsedDate:
    """Parse a GEDCOM ``DATE`` value. Unknown forms keep the raw text and flag it."""
    raw = (value or "").strip()
    if not raw:
        return ParsedDate(raw=raw, start=None, end=None, precision="unparsed")
    text = " ".join(raw.upper().split())

    # A qualifier prefixes a simple date: ABT 1909, BEF 12 MAR 1900, CAL 1700.
    head, _, tail = text.partition(" ")
    qualifier = _QUALIFIERS.get(head)
    if qualifier and tail:
        inner = _single(tail)
        if inner:
            # The qualifier's date is the anchor, kept in ``start`` so a timeline can still
            # sort and print it; ``precision`` records that the event is only known to be
            # before/after/around that anchor rather than exactly on it.
            return ParsedDate(raw=raw, start=inner[0], end=None, precision=qualifier)

    # Ranges and periods, each side parsed as a simple date.
    if text.startswith("BET ") and " AND " in text:
        left, right = (part.strip() for part in text[4:].split(" AND ", 1))
        parsed = (_single(left), _single(right))
        if all(parsed):
            return ParsedDate(raw=raw, start=parsed[0][0], end=parsed[1][0], precision="range")
    if text.startswith("FROM "):
        body = text[5:]
        if " TO " in body:
            left, right = (part.strip() for part in body.split(" TO ", 1))
            parsed = (_single(left), _single(right))
            if all(parsed):
                return ParsedDate(raw=raw, start=parsed[0][0], end=parsed[1][0], precision="range")
        else:
            parsed = _single(body)
            if parsed:
                return ParsedDate(raw=raw, start=parsed[0], end=None, precision="range")
    if text.startswith("TO "):
        parsed = _single(text[3:])
        if parsed:
            return ParsedDate(raw=raw, start=None, end=parsed[0], precision="range")

    # A simple date, including an already-ISO value.
    parsed = _single(text)
    if parsed:
        return ParsedDate(raw=raw, start=parsed[0], end=None, precision=parsed[1])

    # A dash range (1877-1881), tried after a simple date so 1922-05-17 is not split.
    if text.count("-") == 1:
        left, right = text.split("-", 1)
        ends = (_single(left), _single(right))
        if all(ends):
            return ParsedDate(raw=raw, start=ends[0][0], end=ends[1][0], precision="range")

    # A dual year (1699/1700, or 1642/43 where the second year shares the first's century).
    if "/" in text:
        left, right = text.split("/", 1)
        first = _single(left)
        if first and _TWO_DIGIT_YEAR_RE.match(right) and len(first[0]) == 4:
            return ParsedDate(raw=raw, start=first[0], end=first[0][:2] + right, precision="range")
        second = _single(right)
        if first and second:
            return ParsedDate(raw=raw, start=first[0], end=second[0], precision="range")

    return ParsedDate(raw=raw, start=raw, end=None, precision="unparsed")
