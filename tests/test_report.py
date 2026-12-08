"""The report renderer: every claim must carry its source, in both formats."""

from __future__ import annotations

import duckdb

from genealogy.ingest import IngestResult, _assertion, insert
from genealogy.report import date_key, render, render_html, render_markdown
from genealogy.schema import ddl


def _seed(conn: duckdb.DuckDBPyConnection) -> None:
    """One person with two dated events and one newspaper mention."""
    result = IngestResult(
        people=[
            {
                "person_id": "p1",
                "canonical_name": "William & Waugh",
                "sex": "M",
                "birth_date": "28 April 1775",
                "death_date": "14 Aug 1852",
            }
        ],
        places=[
            {"place_id": "pl1", "name": "Alexandria, Virginia, USA"},
            {"place_id": "pl2", "name": "Wilkes County, North Carolina, USA"},
        ],
        events=[
            {
                "event_id": "e1",
                "type": "Enslavement Article for Runaway/Fugitive",
                "date_start": "21 Mar 1820",
                "date_end": None,
                "date_precision": "day",
                "place_id": "pl1",
            },
            {
                "event_id": "e2",
                "type": "DEAT",
                "date_start": "14 Aug 1852",
                "date_end": None,
                "date_precision": "day",
                "place_id": "pl2",
            },
        ],
        participations=[
            {"event_id": "e1", "person_id": "p1", "role": "principal"},
            {"event_id": "e2", "person_id": "p1", "role": "principal"},
        ],
        records=[
            {
                "record_id": "pg1",
                "source_id": "chronicling_america",
                "record_kind": "newspaper_page",
                "record_url": "http://example.test/page",
                "title": "Spirit & age",
                "record_date": "1852-09-08",
                "snippet": "[[tag]]WILLIAM[[/tag]] Waugh died at his residence.",
                "image_url": None,
                "record_key": "http://example.test/page",
            }
        ],
        assertions=[
            _assertion("p1", "has_event", "e1", "waugh", "@I1@ INDI", "gedcom_import"),
            _assertion("p1", "has_event", "e2", "waugh", "@I1@ INDI", "gedcom_import"),
            _assertion("p1", "has_name", "William & Waugh", "waugh", "@I1@ INDI", "gedcom_import"),
            _assertion(
                "p1",
                "mentioned_in",
                "pg1",
                "chronicling_america",
                "http://example.test/page",
                "chronicling_america_name_match",
            ),
        ],
    )
    insert(conn, result, "waugh")


def _connect() -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(":memory:")
    conn.execute(ddl())
    _seed(conn)
    return conn


def test_date_key_orders_gedcom_dates():
    assert date_key("28 April 1775") < date_key("21 Mar 1820")
    assert date_key("21 Mar 1820") < date_key("14 Aug 1852")
    assert date_key("Feb 1880") < date_key("2 January 1963")
    assert date_key("Aft. Oct 1896")[0] == 1896
    assert date_key(None) == (9999, 0, 0)


def test_date_key_orders_iso_dates_by_day():
    """Ingest now writes ISO values; the sort key must keep their month and day."""
    assert date_key("1852-09") < date_key("1852-10-01")
    assert date_key("1852-09-08") < date_key("1852-09-09")
    assert date_key("1852") < date_key("1853-01-01")


def test_markdown_puts_events_in_date_order():
    conn = _connect()
    try:
        text = render_markdown(conn, "p1")
    finally:
        conn.close()
    assert text is not None
    assert "# William & Waugh" in text
    # "14 Aug 1852" also appears in the header as the death date, so compare
    # positions inside the timeline section, not in the whole document.
    timeline = text.split("## Timeline", 1)[1]
    assert timeline.index("21 Mar 1820") < timeline.index("14 Aug 1852")


def test_markdown_cites_every_claim():
    """Four assertions, four source lines: nothing renders without a pointer."""
    conn = _connect()
    try:
        text = render_markdown(conn, "p1")
    finally:
        conn.close()
    assert text is not None
    assert text.count("Source:") == 4
    assert "`waugh` `@I1@ INDI`" in text
    assert "http://example.test/page" in text


def test_html_escapes_text_and_links_the_page():
    conn = _connect()
    try:
        page = render_html(conn, "p1")
    finally:
        conn.close()
    assert page is not None
    assert "&amp;" in page
    assert "William & Waugh" not in page
    assert 'href="http://example.test/page"' in page
    assert "<h2>Timeline</h2>" in page


def test_unknown_person_returns_none():
    conn = _connect()
    try:
        assert render(conn, "missing") is None
    finally:
        conn.close()
