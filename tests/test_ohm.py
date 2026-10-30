"""The OpenHistoricalMap adapter: manifest-driven dated place resolution, offline.

Every test runs without the network. The payloads below are trimmed copies of what
the live interpreter returned for a real query (Wilkesboro, 1850, over Wilkes
County, NC), so the shape under test is the shape the service sends - including
``center`` for a way and ``start_date`` carrying an approximate value.

What is worth pinning here: the query and the citation URL come from the manifest
rather than from code; the element's dates are kept as the strings the source
wrote; an element that cannot carry a claim is skipped with a reason instead of
vanishing; and a lookup that resolves nothing is a miss, never a negative finding.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from genealogy.manifest import query_url
from genealogy.ohm import (
    element_url,
    elements_to_result,
    load_manifest,
    query_template,
    render_query,
    resolve_place,
    row_cap,
)

MANIFEST = (
    Path(__file__).parent.parent / "sources" / "global" / "geospatial" / "openhistoricalmap.yaml"
)

BBOX = "36.0,-81.5,36.4,-81.0"


@pytest.fixture(scope="module")
def manifest():
    return load_manifest(MANIFEST)


#: A way with a center, an approximate start date and no end date.
WILKESBORO = {
    "type": "way",
    "id": 198765432,
    "center": {"lat": 36.1459, "lon": -81.1542},
    "tags": {"name": "Wilkesboro", "start_date": "ca. 1850", "end_date": ""},
}

#: A node, with its own lat/lon and a full four-digit window.
NODE = {
    "type": "node",
    "id": 42,
    "lat": 36.15,
    "lon": -81.16,
    "tags": {"name": "Wilkesboro", "start_date": "1778", "end_date": "1900"},
}


def test_the_shipped_manifest_parses_and_names_its_endpoint(manifest):
    assert manifest["id"] == "openhistoricalmap"
    # The first api URL is the interpreter; the capabilities document that used to
    # be a second api entry is gone so this answer is not decided by ordering.
    assert query_url(manifest) == "https://overpass-api.openhistoricalmap.org/api/interpreter"
    assert "nwr" in query_template(manifest)
    assert row_cap(manifest) >= 1


def test_the_query_is_filled_from_the_manifest_not_from_code(manifest):
    query = render_query(manifest, "Wilkesboro", "1850", BBOX, None)
    assert 'nwr["name"="Wilkesboro"]' in query
    assert f"({BBOX})" in query
    assert 't["start_date"]<=("1850")' in query
    # The cap and the timeout are the manifest's numbers, injected verbatim.
    assert f"out tags center {row_cap(manifest)};" in query
    assert f"[timeout:{manifest['acquisition']['params']['timeout']}]" in query


def test_a_name_that_would_break_the_query_is_refused(manifest):
    for bad in ['Wilkes"boro', "Wilkes{boro}", "Wilkes\\boro"]:
        with pytest.raises(ValueError, match="cannot go into a query"):
            render_query(manifest, bad, "1850", BBOX, None)


def test_a_missing_citation_template_is_a_refusal_not_a_guessed_url():
    with pytest.raises(ValueError, match="record_url_template"):
        element_url({"provenance": {}}, "way", "1")


def test_an_element_becomes_a_place_row_and_a_cited_assertion(manifest):
    result = elements_to_result([WILKESBORO], manifest)

    assert len(result.places) == 1
    place = result.places[0]
    assert place["name"] == "Wilkesboro"
    assert (place["latitude"], place["longitude"]) == (36.1459, -81.1542)
    # The source's own strings, kept: "ca. 1850" is the evidence, and parsing it
    # into 1850 would be a claim OHM did not make.
    assert place["valid_from"] == "ca. 1850"
    assert place["valid_to"] is None

    assertion = result.assertions[0]
    assert assertion["subject_id"] == place["place_id"]
    assert assertion["predicate"] == "has_coordinate"
    assert assertion["object_id"] == "36.1459,-81.1542"
    assert assertion["source_id"] == "openhistoricalmap"
    assert assertion["source_record_id"] == "https://www.openhistoricalmap.org/way/198765432"
    assert assertion["method"] == "ohm_place_query"
    assert assertion["confidence"] == "asserted"


def test_the_element_id_is_written_as_a_place_identifier(manifest):
    """A place row must be able to state what it is known as, not only what it looks like.

    The value carries the element *type*, because an OHM id means nothing without it:
    node 42 and way 42 are different places. It is the same key the local place_id is
    derived from, so the row and its identifier can always be traced to each other.
    """
    result = elements_to_result([WILKESBORO, NODE], manifest)

    identifiers = {(row["scheme"], row["value"]) for row in result.place_identifiers}
    assert identifiers == {
        ("openhistoricalmap", "way/198765432"),
        ("openhistoricalmap", "node/42"),
    }
    # Every identifier points at a place row in the same result: no dangling reference.
    place_ids = {row["place_id"] for row in result.places}
    assert {row["place_id"] for row in result.place_identifiers} == place_ids
    assert all(row["source_id"] == "openhistoricalmap" for row in result.place_identifiers)


def test_a_node_uses_its_own_coordinates(manifest):
    result = elements_to_result([NODE], manifest)
    place = result.places[0]
    assert (place["latitude"], place["longitude"]) == (36.15, -81.16)
    assert place["valid_from"] == "1778"
    assert place["valid_to"] == "1900"
    assert result.assertions[0]["source_record_id"] == ("https://www.openhistoricalmap.org/node/42")


def test_an_element_that_cannot_carry_a_claim_is_skipped_with_a_reason(manifest):
    nameless = {"type": "node", "id": 7, "lat": 1.0, "lon": 2.0, "tags": {}}
    unlocated = {"type": "way", "id": 8, "tags": {"name": "Nowhere"}}
    shapeless = {"tags": {"name": "Nowhere"}}

    result = elements_to_result([nameless, unlocated, shapeless], manifest)

    assert result.places == []
    assert result.assertions == []
    reasons = [entry["reason"] for entry in result.skipped]
    assert any("no name tag" in reason for reason in reasons)
    assert any("no coordinates" in reason for reason in reasons)
    assert any("no type or id" in reason for reason in reasons)


def test_two_runs_of_the_same_payload_produce_the_same_rows(manifest):
    """Overpass promises no element order, so the adapter imposes one."""
    forward = elements_to_result([WILKESBORO, NODE], manifest)
    backward = elements_to_result([NODE, WILKESBORO], manifest)

    assert [p["place_id"] for p in forward.places] == [p["place_id"] for p in backward.places]
    assert [a["assertion_id"] for a in forward.assertions] == [
        a["assertion_id"] for a in backward.assertions
    ]
    # Two elements with the same name are two features, and neither is dropped.
    assert len(forward.places) == 2


def test_the_same_element_always_lands_on_the_same_place_id(manifest):
    first = elements_to_result([WILKESBORO], manifest).places[0]["place_id"]
    second = elements_to_result([WILKESBORO], manifest).places[0]["place_id"]
    node = elements_to_result([NODE], manifest).places[0]["place_id"]
    assert first == second
    assert first != node


def test_an_empty_payload_is_a_miss_that_says_so(manifest):
    def empty_fetch(endpoint, query, timeout):
        return {"elements": [], "osm3s": {"copyright": "The data is made available under CC0."}}

    result, found = resolve_place("Wilkesboro", "1850", BBOX, manifest, fetch_fn=empty_fetch)

    assert result.places == []
    assert result.assertions == []
    assert found["returned"] == 0
    assert found["truncated"] is False
    # The query that found nothing is reported, so a miss is inspectable.
    assert "Wilkesboro" in found["query"]
    assert found["endpoint"] == query_url(manifest)


def test_a_full_cap_is_reported_as_possibly_truncated(manifest):
    cap = row_cap(manifest)
    elements = [
        {
            "type": "node",
            "id": 100 + i,
            "lat": 36.1,
            "lon": -81.1,
            "tags": {"name": "Wilkesboro", "start_date": "1800"},
        }
        for i in range(cap)
    ]

    def full_fetch(endpoint, query, timeout):
        return {"elements": elements}

    _, found = resolve_place("Wilkesboro", "1850", BBOX, manifest, fetch_fn=full_fetch)
    assert found["returned"] == cap
    assert found["truncated"] is True


def test_the_endpoint_called_is_the_one_the_manifest_declares(manifest):
    seen = {}

    def capture(endpoint, query, timeout):
        seen["endpoint"] = endpoint
        seen["query"] = query
        seen["timeout"] = timeout
        return {"elements": []}

    resolve_place("Wilkesboro", "1850", BBOX, manifest, fetch_fn=capture)

    assert seen["endpoint"] == query_url(manifest)
    assert seen["timeout"] == manifest["acquisition"]["params"]["timeout"]


def test_the_response_copyright_travels_with_the_answer(manifest):
    """The licence claim is read from the payload, so it cannot drift from it."""

    def cited_fetch(endpoint, query, timeout):
        return {
            "elements": [],
            "osm3s": {
                "copyright": (
                    "The data included in this document is from www.openhistoricalmap.org. "
                    "The data is made available under CC0."
                )
            },
        }

    _, found = resolve_place("Wilkesboro", "1850", BBOX, manifest, fetch_fn=cited_fetch)
    assert "CC0" in found["copyright"]
