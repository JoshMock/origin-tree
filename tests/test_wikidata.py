"""The Wikidata adapter: manifest-driven fetch, normalise to canonical rows.

Tests run offline. The payload below is a trimmed wbgetentities response shaped
like the real one (verified against Q42 on 2026-10-26): claims carry references,
times carry precision, item values carry ids. Fetching is exercised separately by
hand — a test that hits the network is a test that fails when the network does.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from genealogy.ingest import insert
from genealogy.query import person_report
from genealogy.schema import ddl
from genealogy.wikidata import _time_text, ingest_qids, load_manifest, normalise

MANIFEST = Path(__file__).parent.parent / "sources" / "wikidata.yaml"

# A person with a referenced birth date, an unreferenced birthplace, a mother,
# a sex statement, and an alias.
PAYLOAD = {
    "entities": {
        "Q42": {
            "type": "item",
            "id": "Q42",
            "labels": {"en": {"language": "en", "value": "Douglas Adams"}},
            "aliases": {"en": [{"language": "en", "value": "Douglas Noel Adams"}]},
            "claims": {
                "P569": [
                    {
                        "rank": "normal",
                        "mainsnak": {
                            "datavalue": {
                                "value": {
                                    "time": "+1952-03-11T00:00:00Z",
                                    "timezone": 0,
                                    "precision": 11,
                                },
                                "type": "time",
                            }
                        },
                        "references": [
                            {
                                "snaks": {
                                    "P248": [
                                        {
                                            "datavalue": {
                                                "value": {
                                                    "entity-type": "item",
                                                    "numeric-id": 5375741,
                                                    "id": "Q5375741",
                                                }
                                            }
                                        }
                                    ],
                                    "P854": [
                                        {
                                            "datavalue": {
                                                "value": "https://www.viaf.org/viaf/119033364"
                                            }
                                        }
                                    ],
                                }
                            }
                        ],
                    }
                ],
                "P19": [
                    {
                        "rank": "normal",
                        "mainsnak": {
                            "datavalue": {
                                "value": {"entity-type": "item", "numeric-id": 350, "id": "Q350"}
                            }
                        },
                    }
                ],
                "P25": [
                    {
                        "rank": "normal",
                        "mainsnak": {
                            "datavalue": {
                                "value": {
                                    "entity-type": "item",
                                    "numeric-id": 14623678,
                                    "id": "Q14623678",
                                }
                            }
                        },
                    }
                ],
                "P21": [
                    {
                        "rank": "normal",
                        "mainsnak": {
                            "datavalue": {
                                "value": {
                                    "entity-type": "item",
                                    "numeric-id": 6581097,
                                    "id": "Q6581097",
                                }
                            }
                        },
                    }
                ],
                "P569_deprecated": [],
                "P31": [
                    {
                        "rank": "normal",
                        "mainsnak": {
                            "datavalue": {
                                "value": {
                                    "entity-type": "item",
                                    "numeric-id": 5,
                                    "id": "Q5",
                                }
                            }
                        },
                    }
                ],
            },
        }
    }
}

LABELS = {"Q350": "Cambridge"}


@pytest.fixture(scope="module")
def manifest():
    return load_manifest(MANIFEST)


def test_manifest_is_a_source_descriptor(manifest):
    """The adapter is driven by the file, so its required fields must be present."""
    assert manifest["id"] == "wikidata"
    assert manifest["licence"]["status"] == "open"
    assert manifest["acquisition"]["method"] == "api"
    assert manifest["schema"]["claims"]["P569"]["predicate"] == "birth_date"
    assert manifest["provenance"]["required"] is True


def test_time_text_respects_precision():
    assert _time_text({"time": "+1952-03-11T00:00:00Z", "precision": 11}) == "1952-03-11"
    assert _time_text({"time": "+1952-03-00T00:00:00Z", "precision": 10}) == "1952-03"
    assert _time_text({"time": "+1952-00-00T00:00:00Z", "precision": 9}) == "1952"
    assert _time_text({"time": "-0044-03-15T00:00:00Z", "precision": 11}) == "-0044-03-15"


def test_normalise_maps_claims_to_canonical_rows(manifest):
    result = normalise(PAYLOAD, manifest, labels=LABELS)
    assert len(result.people) == 1
    person = result.people[0]
    assert person["canonical_name"] == "Douglas Adams"
    assert person["birth_date"] == "1952-03-11"
    assert person["sex"] == "M"
    predicates = {a["predicate"] for a in result.assertions}
    assert {"has_name", "birth_date", "birthplace", "mother", "has_sex"} <= predicates


def test_reference_url_becomes_the_source_record(manifest):
    """The citation must point at the authority Wikidata cites, not at Wikidata."""
    result = normalise(PAYLOAD, manifest, labels=LABELS)
    birth = next(a for a in result.assertions if a["predicate"] == "birth_date")
    assert birth["source_record_id"] == "https://www.viaf.org/viaf/119033364"
    assert birth["source_id"] == "wikidata"
    assert birth["method"] == "wikidata_import"


def test_unreferenced_claim_keeps_no_pointer(manifest):
    """An assertion with no reference is visibly unreferenced rather than silently trusted."""
    result = normalise(PAYLOAD, manifest, labels=LABELS)
    birthplace = next(a for a in result.assertions if a["predicate"] == "birthplace")
    assert birthplace["source_record_id"] is None


def test_place_claim_creates_a_place_row(manifest):
    result = normalise(PAYLOAD, manifest, labels=LABELS)
    assert len(result.places) == 1
    assert result.places[0]["name"] == "Cambridge"


def test_aliases_become_name_rows(manifest):
    result = normalise(PAYLOAD, manifest, labels=LABELS)
    names = {row["name"] for row in result.names}
    assert {"Douglas Adams", "Douglas Noel Adams"} <= names


def test_entity_valued_person_claim_keeps_the_qid(manifest):
    """Until identity resolution exists, a mother stays a QID — not a guessed label."""
    result = normalise(PAYLOAD, manifest, labels=LABELS)
    mother = next(a for a in result.assertions if a["predicate"] == "mother")
    assert mother["object_id"] == "Q14623678"


def test_normalised_rows_insert_and_report(manifest, tmp_path):
    """The adapter's output must survive the same insert path GEDCOM ingestion uses."""
    path = tmp_path / "wd.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        result = normalise(PAYLOAD, manifest, labels=LABELS)
        insert(conn, result, "wikidata")
        person_id = result.people[0]["person_id"]
        report = person_report(conn, person_id)
        assert report is not None
        assert "Douglas Adams" in report
        assert "1952-03-11" in report
        assert "Cambridge" in report
        assert "viaf.org/viaf/119033364" in report
        assert "source wikidata" in report
    finally:
        conn.close()


def test_ingest_qids_reads_the_manifest(manifest, monkeypatch):
    """ingest_qids must take its endpoint and mapping from the manifest, not from code."""
    calls = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"entities": {}}'

    def fake_urlopen(request, timeout=None):
        calls["url"] = request.full_url
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(ValueError):
        ingest_qids(["Q42"], MANIFEST)
    assert "wikidata.org/w/api.php" in calls["url"]
    assert "wbgetentities" in calls["url"]


# A county with P31 = Q515 (city) - not a human, must be skipped.
COUNTY_PAYLOAD = {
    "entities": {
        "Q430328": {
            "type": "item",
            "id": "Q430328",
            "labels": {"en": {"language": "en", "value": "Wilkes County"}},
            "claims": {
                "P31": [
                    {
                        "rank": "normal",
                        "mainsnak": {
                            "datavalue": {
                                "value": {
                                    "entity-type": "item",
                                    "numeric-id": 515,
                                    "id": "Q515",
                                }
                            }
                        },
                    }
                ]
            },
        }
    }
}

# An entity with no P31 claim at all - also not confirmed human, must be skipped.
NO_P31_PAYLOAD = {
    "entities": {
        "Q999999": {
            "type": "item",
            "id": "Q999999",
            "labels": {"en": {"language": "en", "value": "Something"}},
            "claims": {},
        }
    }
}

# A human with P31 = Q5 - must be imported.
HUMAN_PAYLOAD = {
    "entities": {
        "Q500": {
            "type": "item",
            "id": "Q500",
            "labels": {"en": {"language": "en", "value": "A Person"}},
            "claims": {
                "P31": [
                    {
                        "rank": "normal",
                        "mainsnak": {
                            "datavalue": {
                                "value": {
                                    "entity-type": "item",
                                    "numeric-id": 5,
                                    "id": "Q5",
                                }
                            }
                        },
                    }
                ]
            },
        }
    }
}


def test_county_is_skipped_with_reason(manifest):
    """A county (P31 = Q515) must not become a person row named 'Wilkes County'."""
    result = normalise(COUNTY_PAYLOAD, manifest)
    assert len(result.people) == 0
    assert len(result.names) == 0
    assert len(result.identifiers) == 0
    assert len(result.assertions) == 0
    assert len(result.skipped) == 1
    assert result.skipped[0]["qid"] == "Q430328"
    assert "P31" in result.skipped[0]["reason"]
    assert "place support" in result.skipped[0]["reason"]


def test_entity_without_p31_is_skipped(manifest):
    """An entity with no P31 claim is not confirmed human and must be skipped."""
    result = normalise(NO_P31_PAYLOAD, manifest)
    assert len(result.people) == 0
    assert len(result.skipped) == 1
    assert result.skipped[0]["qid"] == "Q999999"
    assert "no P31" in result.skipped[0]["reason"]


def test_human_entity_is_imported(manifest):
    """An entity with P31 = Q5 (human) is imported as a person row."""
    result = normalise(HUMAN_PAYLOAD, manifest)
    assert len(result.people) == 1
    assert result.people[0]["canonical_name"] == "A Person"
    assert len(result.skipped) == 0
