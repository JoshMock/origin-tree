"""The VIAF adapter: manifest-driven fetch, normalise to canonical rows.

Tests run offline. The payloads below are trimmed SRW envelopes shaped like
the real ones (verified against VIAF on 2026-10-28): the namespace prefix
varies per record, a single record arrives as a dict rather than a list,
and an empty response omits the ``records`` key entirely. Fetching is
exercised separately by hand - a test that hits the network is a test that
fails when the network does.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from genealogy.ingest import insert
from genealogy.query import person_report
from genealogy.schema import ddl
from genealogy.viaf import (
    _build_query,
    _extract_number_of_records,
    _extract_records,
    _find_cluster,
    load_manifest,
    normalise,
)

MANIFEST = Path(__file__).parent.parent / "sources" / "global" / "identifiers" / "viaf.yaml"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def manifest():
    return load_manifest(MANIFEST)


def test_manifest_is_a_source_descriptor(manifest):
    """The adapter is driven by the file, so its required fields must be present."""
    assert manifest["id"] == "viaf"
    assert manifest["licence"]["status"] == "open"
    assert manifest["acquisition"]["method"] == "api"
    assert manifest["acquisition"]["query_index"] == "local.personalNames"
    assert manifest["provenance"]["required"] is True


def test_build_query_uses_manifest_index(manifest):
    """The query must be assembled from the manifest's index and relation."""
    query = _build_query(manifest, "William Waugh")
    assert query == 'local.personalNames all "William Waugh"'


# A multi-record SRW envelope, shaped like the real response for "William Waugh"
# with maximumRecords=10. Namespace prefixes vary per record (ns2, ns3, ns4).
MULTI_RECORD_PAYLOAD = {
    "searchRetrieveResponse": {
        "numberOfRecords": {"xsi:type": "xsd:nonNegativeInteger", "content": 27},
        "records": {
            "record": [
                {
                    "recordData": {
                        "ns2:VIAFCluster": {
                            "ns2:viafID": "9552161274840147650002",
                            "ns2:mainHeadings": {"ns2:data": {"ns2:text": "Waugh, Joseph W"}},
                        }
                    }
                },
                {
                    "recordData": {
                        "ns3:VIAFCluster": {
                            "ns3:viafID": "124145857857623021497",
                            "ns3:mainHeadings": {
                                "ns3:data": [
                                    {"ns3:text": "Nicholson, William, 1872-1949"},
                                    {"ns3:text": "William Nicholson"},
                                ]
                            },
                            "ns3:x400s": {
                                "ns3:data": [
                                    {"ns3:text": "Nicholson, W."},
                                ]
                            },
                        }
                    }
                },
                {
                    "recordData": {
                        "ns4:VIAFCluster": {
                            "ns4:viafID": "42154440082235340905",
                            "ns4:mainHeadings": {
                                "ns4:data": {"ns4:text": "Waugh, William A., 1832-1901"}
                            },
                        }
                    }
                },
            ]
        },
    }
}


def test_normalise_maps_multiple_records(manifest):
    """Several records produce one person per cluster, with stable order."""
    result = normalise(MULTI_RECORD_PAYLOAD, manifest)
    assert len(result.people) == 3
    assert result.people[0]["canonical_name"] == "Waugh, Joseph W"
    assert result.people[1]["canonical_name"] == "Nicholson, William, 1872-1949"
    assert result.people[2]["canonical_name"] == "Waugh, William A., 1832-1901"
    # Identifiers: one per cluster
    assert len(result.identifiers) == 3
    assert result.identifiers[0]["scheme"] == "viaf"
    assert result.identifiers[0]["value"] == "9552161274840147650002"
    # Names: preferred + alternates
    # First person: 1 name; second: 2 preferred + 1 alt = 3; third: 1
    assert len(result.names) == 5
    # Assertions: one per name
    assert len(result.assertions) == 5


def test_normalise_reports_truncation(manifest):
    """When numberOfRecords exceeds the page, the result records it."""
    result = normalise(MULTI_RECORD_PAYLOAD, manifest)
    truncated = [s for s in result.skipped if s.get("reason") == "truncated"]
    assert len(truncated) == 1
    assert truncated[0]["numberOfRecords"] == 27
    assert truncated[0]["returned"] == 3


# A single-record response: record is a dict, not a list.
# This is the XML-to-JSON artefact the parser must handle.
SINGLE_RECORD_PAYLOAD = {
    "searchRetrieveResponse": {
        "numberOfRecords": {"xsi:type": "xsd:nonNegativeInteger", "content": 27},
        "records": {
            "record": {
                "recordData": {
                    "ns2:VIAFCluster": {
                        "ns2:viafID": "9552161274840147650002",
                        "ns2:mainHeadings": {"ns2:data": {"ns2:text": "Waugh, Joseph W"}},
                    }
                }
            }
        },
    }
}


def test_single_record_object_is_normalised_to_list(manifest):
    """A single record arriving as a dict (not a list) must still produce rows."""
    result = normalise(SINGLE_RECORD_PAYLOAD, manifest)
    assert len(result.people) == 1
    assert result.people[0]["canonical_name"] == "Waugh, Joseph W"
    assert len(result.identifiers) == 1
    assert result.identifiers[0]["value"] == "9552161274840147650002"
    assert len(result.names) == 1
    assert len(result.assertions) == 1


# An empty response: no records key at all.
EMPTY_PAYLOAD = {
    "searchRetrieveResponse": {
        "numberOfRecords": {"xsi:type": "xsd:nonNegativeInteger", "content": 0},
    }
}


def test_empty_response_produces_no_rows(manifest):
    """An empty response must produce no rows and no crashes."""
    result = normalise(EMPTY_PAYLOAD, manifest)
    assert len(result.people) == 0
    assert len(result.identifiers) == 0
    assert len(result.names) == 0
    assert len(result.assertions) == 0
    assert len(result.skipped) == 0


# A response where records is present but null.
NULL_RECORDS_PAYLOAD = {
    "searchRetrieveResponse": {
        "numberOfRecords": {"xsi:type": "xsd:nonNegativeInteger", "content": 0},
        "records": None,
    }
}


def test_null_records_produces_no_rows(manifest):
    """A null records container must produce no rows and no crashes."""
    result = normalise(NULL_RECORDS_PAYLOAD, manifest)
    assert len(result.people) == 0
    assert len(result.skipped) == 0


# A response with a record that has an unexpected shape (no VIAFCluster).
UNEXPECTED_SHAPE_PAYLOAD = {
    "searchRetrieveResponse": {
        "numberOfRecords": {"xsi:type": "xsd:nonNegativeInteger", "content": 2},
        "records": {
            "record": [
                {"recordData": {"somethingElse": {"data": "not a VIAFCluster"}}},
                {
                    "recordData": {
                        "ns2:VIAFCluster": {
                            "ns2:viafID": "12345",
                            "ns2:mainHeadings": {"ns2:data": {"ns2:text": "Valid, Person"}},
                        }
                    }
                },
            ]
        },
    }
}


def test_unexpected_shape_is_skipped_and_counted(manifest):
    """A record without a VIAFCluster is skipped and counted, not crashed."""
    result = normalise(UNEXPECTED_SHAPE_PAYLOAD, manifest)
    assert len(result.people) == 1
    assert result.people[0]["canonical_name"] == "Valid, Person"
    skipped = [s for s in result.skipped if "no VIAFCluster" in s.get("reason", "")]
    assert len(skipped) == 1


# A response with a cluster that has no viafID.
NO_VIAF_ID_PAYLOAD = {
    "searchRetrieveResponse": {
        "numberOfRecords": {"xsi:type": "xsd:nonNegativeInteger", "content": 1},
        "records": {
            "record": {
                "recordData": {
                    "ns2:VIAFCluster": {
                        "ns2:mainHeadings": {"ns2:data": {"ns2:text": "Name Without ID"}},
                    }
                }
            }
        },
    }
}


def test_cluster_without_viaf_id_is_skipped(manifest):
    """A cluster without a viafID is skipped and counted."""
    result = normalise(NO_VIAF_ID_PAYLOAD, manifest)
    assert len(result.people) == 0
    skipped = [s for s in result.skipped if "no viafID" in s.get("reason", "")]
    assert len(skipped) == 1


# A response with a cluster that has no name data.
NO_NAMES_PAYLOAD = {
    "searchRetrieveResponse": {
        "numberOfRecords": {"xsi:type": "xsd:nonNegativeInteger", "content": 1},
        "records": {
            "record": {
                "recordData": {
                    "ns2:VIAFCluster": {
                        "ns2:viafID": "99999",
                        "ns2:mainHeadings": {},
                    }
                }
            }
        },
    }
}


def test_cluster_without_names_is_skipped(manifest):
    """A cluster without any name data is skipped and counted."""
    result = normalise(NO_NAMES_PAYLOAD, manifest)
    assert len(result.people) == 0
    skipped = [s for s in result.skipped if "no name data" in s.get("reason", "")]
    assert len(skipped) == 1


def test_extract_records_handles_single_dict():
    """_extract_records normalises a single dict to a list."""
    srr = {"records": {"record": {"recordData": {}}}}
    records = _extract_records(srr)
    assert isinstance(records, list)
    assert len(records) == 1


def test_extract_records_handles_list():
    """_extract_records passes a list through unchanged."""
    srr = {"records": {"record": [{"recordData": {}}, {"recordData": {}}]}}
    records = _extract_records(srr)
    assert isinstance(records, list)
    assert len(records) == 2


def test_extract_records_handles_none():
    """_extract_records returns [] when records is null or absent."""
    assert _extract_records({"records": None}) == []
    assert _extract_records({}) == []
    assert _extract_records({"records": {}}) == []


def test_extract_number_of_records_handles_dict():
    """numberOfRecords may be a dict with a content field."""
    srr = {"numberOfRecords": {"xsi:type": "xsd:nonNegativeInteger", "content": 27}}
    assert _extract_number_of_records(srr) == 27


def test_extract_number_of_records_handles_int():
    """numberOfRecords may be a plain int."""
    srr = {"numberOfRecords": 5}
    assert _extract_number_of_records(srr) == 5


def test_extract_number_of_records_handles_missing():
    """Missing numberOfRecords returns 0."""
    assert _extract_number_of_records({}) == 0


def test_find_cluster_detects_namespace_prefix():
    """_find_cluster returns the cluster and the detected namespace prefix."""
    record = {"recordData": {"ns5:VIAFCluster": {"ns5:viafID": "123"}}}
    cluster, prefix = _find_cluster(record)
    assert cluster is not None
    assert prefix == "ns5:"
    assert cluster["ns5:viafID"] == "123"


def test_find_cluster_returns_none_for_missing():
    """_find_cluster returns (None, None) when no VIAFCluster is found."""
    record = {"recordData": {"somethingElse": {}}}
    cluster, prefix = _find_cluster(record)
    assert cluster is None
    assert prefix is None


def test_normalised_rows_insert_and_report(manifest, tmp_path):
    """The adapter's output must survive the same insert path GEDCOM ingestion uses."""
    path = tmp_path / "viaf.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        result = normalise(MULTI_RECORD_PAYLOAD, manifest)
        insert(conn, result, "viaf")
        person_id = result.people[0]["person_id"]
        report = person_report(conn, person_id)
        assert report is not None
        assert "Waugh, Joseph W" in report
        assert "viaf.org/viaf/9552161274840147650002" in report
        assert "source viaf" in report
    finally:
        conn.close()


def test_idempotent_insert_does_not_duplicate(manifest, tmp_path):
    """Re-running the same payload twice against the same database must not duplicate rows."""
    path = tmp_path / "viaf_idem.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        result = normalise(MULTI_RECORD_PAYLOAD, manifest)
        insert(conn, result, "viaf")
        count1 = conn.execute("SELECT count(*) FROM person").fetchone()[0]
        id_count1 = conn.execute("SELECT count(*) FROM person_identifier").fetchone()[0]
        name_count1 = conn.execute("SELECT count(*) FROM person_name").fetchone()[0]
        insert(conn, result, "viaf")
        count2 = conn.execute("SELECT count(*) FROM person").fetchone()[0]
        id_count2 = conn.execute("SELECT count(*) FROM person_identifier").fetchone()[0]
        name_count2 = conn.execute("SELECT count(*) FROM person_name").fetchone()[0]
        assert count1 == count2 == 3
        assert id_count1 == id_count2 == 3
        assert name_count1 == name_count2 == 5
    finally:
        conn.close()


def test_person_id_is_deterministic(manifest):
    """Same VIAF cluster id twice must produce the same person_id."""
    r1 = normalise(MULTI_RECORD_PAYLOAD, manifest)
    r2 = normalise(MULTI_RECORD_PAYLOAD, manifest)
    assert r1.people[0]["person_id"] == r2.people[0]["person_id"]


def test_viaf_url_is_clickable(manifest):
    """The source_record_id must be a clickable VIAF URL."""
    result = normalise(MULTI_RECORD_PAYLOAD, manifest)
    assertions = result.assertions
    assert all("viaf.org/viaf/" in a["source_record_id"] for a in assertions)


def test_live_fixture_multi_record(manifest):
    """The live fixture from a real search must normalise without error."""
    fixture_path = FIXTURES / "viaf_william_waugh.json"
    if not fixture_path.exists():
        pytest.skip("live fixture not present")
    import json

    payload = json.loads(fixture_path.read_text())
    result = normalise(payload, manifest)
    assert len(result.people) > 0
    assert len(result.identifiers) > 0
    assert len(result.names) > 0
    # The live search returns 27 total but only 10 per page
    truncated = [s for s in result.skipped if s.get("reason") == "truncated"]
    assert len(truncated) == 1
    assert truncated[0]["numberOfRecords"] == 27


def test_live_fixture_single_record(manifest):
    """The single-record fixture (maximumRecords=1) must normalise as one person."""
    fixture_path = FIXTURES / "viaf_single_page.json"
    if not fixture_path.exists():
        pytest.skip("live fixture not present")
    import json

    payload = json.loads(fixture_path.read_text())
    result = normalise(payload, manifest)
    assert len(result.people) == 1
    # numberOfRecords=27 but only 1 returned
    truncated = [s for s in result.skipped if s.get("reason") == "truncated"]
    assert len(truncated) == 1
    assert truncated[0]["numberOfRecords"] == 27
    assert truncated[0]["returned"] == 1


def test_live_fixture_empty(manifest):
    """The empty fixture must produce no rows."""
    fixture_path = FIXTURES / "viaf_empty.json"
    if not fixture_path.exists():
        pytest.skip("live fixture not present")
    import json

    payload = json.loads(fixture_path.read_text())
    result = normalise(payload, manifest)
    assert len(result.people) == 0
    assert len(result.skipped) == 0
