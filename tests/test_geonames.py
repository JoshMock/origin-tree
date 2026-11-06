"""The GeoNames adapter: manifest-driven place resolution, offline tests.

Tests run entirely offline against a small fixture dump (a dozen rows) shaped
like the real GeoNames bulk download. The fixture covers the matching rules:
clean three-part match, two-part match, ambiguous name, absent place, idempotent
re-run, and determinism.
"""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

import duckdb
import pytest
import yaml

from genealogy.geonames import (
    DEFAULT_TIER,
    _is_county_name,
    _normalize_state,
    _parse_place_string,
    _strip_county_suffix,
    _tier_applies,
    load_dump,
    load_manifest,
    manifest_tiers,
    resolve_place,
    resolve_places,
    summarise_skips,
)
from genealogy.ingest import insert
from genealogy.schema import ddl

MANIFEST = Path(__file__).parent.parent / "sources" / "global" / "geospatial" / "geonames.yaml"


@pytest.fixture(scope="module")
def manifest():
    return load_manifest(MANIFEST)


def test_manifest_is_a_source_descriptor(manifest):
    """The adapter is driven by the file, so its required fields must be present."""
    assert manifest["id"] == "geonames"
    assert manifest["licence"]["status"] == "open"
    assert manifest["licence"]["id"] == "cc-by-4.0"
    assert manifest["acquisition"]["method"] == "bulk_download"
    assert "cache_dir" in manifest["acquisition"]
    assert manifest["schema"]["coordinate_predicate"] == "has_coordinate"
    assert manifest["provenance"]["required"] is True


def test_normalize_state_handles_abbreviations():
    """State abbreviations and full names both normalize to title case full name."""
    assert _normalize_state("NC") == "North Carolina"
    assert _normalize_state("North Carolina") == "North Carolina"
    assert _normalize_state("TN") == "Tennessee"
    assert _normalize_state("Tennessee") == "Tennessee"
    assert _normalize_state("PA") == "Pennsylvania"
    assert _normalize_state("Unknown") is None


def test_parse_place_string_three_parts():
    """A three-part place string parses into name, admin2_parts, admin1."""
    parsed = _parse_place_string("Wilkesboro, Wilkes, North Carolina, USA")
    assert parsed["name"] == "Wilkesboro"
    assert parsed["admin2_parts"] == ["Wilkes"]
    assert parsed["admin1"] == "North Carolina"
    assert parsed["country"] == "USA"


def test_parse_place_string_two_parts():
    """A two-part place string parses into name and admin1."""
    parsed = _parse_place_string("Wilkesboro, North Carolina")
    assert parsed["name"] == "Wilkesboro"
    assert parsed["admin2_parts"] == []
    assert parsed["admin1"] == "North Carolina"


def test_parse_place_string_one_part():
    """A one-part place string is just a state."""
    parsed = _parse_place_string("North Carolina, USA")
    assert parsed["name"] is None
    assert parsed["admin1"] == "North Carolina"


def test_is_county_name():
    """Names ending with 'County', 'Parish', etc. are recognized as counties."""
    assert _is_county_name("Wilkes County")
    assert _is_county_name("Orleans Parish")
    assert _is_county_name("Wilkesboro") is False
    assert _is_county_name("") is False


def test_strip_county_suffix():
    """County suffixes are stripped for matching against the dump."""
    assert _strip_county_suffix("Wilkes County") == "Wilkes"
    assert _strip_county_suffix("Orleans Parish") == "Orleans"
    assert _strip_county_suffix("Wilkesboro") == "Wilkesboro"


def _make_fixture_dump(tmp_path: Path) -> Path:
    """Create a small GeoNames fixture dump in the expected format.

    The fixture has a dozen rows covering:
    - Wilkesboro, Wilkes, NC (PPL) - clean three-part match
    - Wilkes County, NC (ADM2) - county match
    - North Carolina (ADM1) - state match
    - Henderson County, TN (ADM2) - another county
    - Yuma, Henderson, TN (PPL) - town in Henderson County
    - Two places named "Springfield" (ambiguous)
    """
    cache_dir = tmp_path / "geonames"
    cache_dir.mkdir()

    # Build the dump rows
    rows = [
        # geonameid, name, asciiname, alternatenames, lat, lon, feature_class, feature_code,
        # country_code, cc2, admin1_code, admin2_code, admin3_code, admin4_code, population,
        # elevation, dem, timezone, modification_date
        [
            "4841662",
            "Wilkesboro",
            "Wilkesboro",
            "",
            "36.14653",
            "-81.1598",
            "P",
            "PPL",
            "US",
            "",
            "NC",
            "193",
            "",
            "",
            "3471",
            "370",
            "370",
            "America/New_York",
            "2020-01-01",
        ],
        [
            "4841663",
            "North Wilkesboro",
            "North Wilkesboro",
            "",
            "36.14653",
            "-81.1598",
            "P",
            "PPL",
            "US",
            "",
            "NC",
            "193",
            "",
            "",
            "4000",
            "370",
            "370",
            "America/New_York",
            "2020-01-01",
        ],
        [
            "4841664",
            "Wilkes",
            "Wilkes",
            "",
            "36.1",
            "-81.1",
            "A",
            "ADM2",
            "US",
            "",
            "NC",
            "193",
            "",
            "",
            "",
            "",
            "",
            "America/New_York",
            "2020-01-01",
        ],
        [
            "4841665",
            "North Carolina",
            "North Carolina",
            "",
            "35.5",
            "-80.0",
            "A",
            "ADM1",
            "US",
            "",
            "NC",
            "",
            "",
            "",
            "",
            "",
            "",
            "America/New_York",
            "2020-01-01",
        ],
        [
            "4841666",
            "Henderson",
            "Henderson",
            "",
            "35.4",
            "-82.5",
            "A",
            "ADM2",
            "US",
            "",
            "TN",
            "077",
            "",
            "",
            "",
            "",
            "",
            "America/Chicago",
            "2020-01-01",
        ],
        [
            "4841667",
            "Yuma",
            "Yuma",
            "",
            "35.8",
            "-82.8",
            "P",
            "PPL",
            "US",
            "",
            "TN",
            "077",
            "",
            "",
            "100",
            "300",
            "300",
            "America/Chicago",
            "2020-01-01",
        ],
        # Two Springfields - ambiguous
        [
            "4841668",
            "Springfield",
            "Springfield",
            "",
            "37.0",
            "-93.0",
            "P",
            "PPL",
            "US",
            "",
            "MO",
            "077",
            "",
            "",
            "1000",
            "400",
            "400",
            "America/Chicago",
            "2020-01-01",
        ],
        [
            "4841669",
            "Springfield",
            "Springfield",
            "",
            "39.0",
            "-89.0",
            "P",
            "PPL",
            "US",
            "",
            "IL",
            "077",
            "",
            "",
            "2000",
            "400",
            "400",
            "America/Chicago",
            "2020-01-01",
        ],
        # Adams County, PA
        [
            "4841670",
            "Adams",
            "Adams",
            "",
            "39.8",
            "-77.2",
            "A",
            "ADM2",
            "US",
            "",
            "PA",
            "001",
            "",
            "",
            "",
            "",
            "",
            "America/New_York",
            "2020-01-01",
        ],
        # Alexandria, VA
        [
            "4841671",
            "Alexandria",
            "Alexandria",
            "",
            "38.8",
            "-77.0",
            "P",
            "PPL",
            "US",
            "",
            "VA",
            "510",
            "",
            "",
            "10000",
            "10",
            "10",
            "America/New_York",
            "2020-01-01",
        ],
    ]

    # Write the dump as a zip file
    zip_path = cache_dir / "US.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        output = io.StringIO()
        writer = csv.writer(output, delimiter="\t")
        for row in rows:
            writer.writerow(row)
        zf.writestr("US.txt", output.getvalue())

    # Write admin1 codes
    admin1_path = cache_dir / "admin1CodesASCII.txt"
    with admin1_path.open("w", encoding="utf-8") as f:
        f.write("US.NC\tNorth Carolina\tNC\t37.0\t-79.0\n")
        f.write("US.TN\tTennessee\tTN\t36.0\t-86.0\n")
        f.write("US.PA\tPennsylvania\tPA\t40.0\t-77.0\n")
        f.write("US.VA\tVirginia\tVA\t38.0\t-78.0\n")

    # Write admin2 codes
    admin2_path = cache_dir / "admin2Codes.txt"
    with admin2_path.open("w", encoding="utf-8") as f:
        f.write("US.NC.193\tWilkes\t36.1\t-81.1\n")
        f.write("US.TN.077\tHenderson\t35.4\t-82.5\n")
        f.write("US.PA.001\tAdams\t39.8\t-77.2\n")

    return cache_dir


@pytest.fixture
def fixture_dump(tmp_path):
    """Create a fixture dump and return the cache directory."""
    return _make_fixture_dump(tmp_path)


#: The four tiers the shipped manifest declares, as a fixture manifest block. Kept
#: next to the fixture so the tests exercise the same ladder, not a simplified one.
TIER_LADDER = """  tiers:
    - name: name_admin1_admin2
      method: geonames_place_resolution
      confidence: asserted
    - name: name_admin1
      method: geonames_place_resolution_no_admin2
      confidence: inferred
    - name: name_admin2
      method: geonames_place_resolution_no_admin1
      confidence: inferred
    - name: name_only
      method: geonames_place_resolution_name_only
      confidence: inferred
"""


def _manifest_text(cache_dir: Path, ladder: str = "") -> str:
    """A fixture manifest pointing at the fixture dump, with an optional tier ladder."""
    return f"""id: geonames
title: GeoNames
kind: source
provider: GeoNames
acquisition:
  method: bulk_download
  urls:
    - url: https://download.geonames.org/export/dump/
      type: download
  bulk_dump:
    country_file: US.zip
    admin1_file: admin1CodesASCII.txt
    admin2_file: admin2Codes.txt
    feature_classes: [P, A]
  cache_dir: {cache_dir}
  auth: none
  size_estimate: test fixture
  refresh: daily
coverage:
  dates: present
  places: US
  entities: [place]
licence:
  status: open
  id: cc-by-4.0
  url: https://www.geonames.org/copyright.html
  note: test fixture
schema:
  entity: []
  coordinate_predicate: has_coordinate
{ladder}joins: []
provenance:
  required: true
  record_pointer: GeoNames URL
  record_url_template: "https://www.geonames.org/{{geonames_id}}"
"""


@pytest.fixture
def fixture_manifest(tmp_path, fixture_dump):
    """Create a manifest pointing at the fixture dump, declaring no ladder."""
    manifest_path = tmp_path / "geonames.yaml"
    manifest_path.write_text(_manifest_text(fixture_dump), encoding="utf-8")
    return manifest_path


@pytest.fixture
def tiered_manifest(tmp_path, fixture_dump):
    """The same dump, with the four-tier ladder the shipped manifest declares."""
    manifest_path = tmp_path / "geonames-tiered.yaml"
    manifest_path.write_text(_manifest_text(fixture_dump, TIER_LADDER), encoding="utf-8")
    return manifest_path


def test_load_dump_reads_fixture(fixture_manifest):
    """The dump loader reads the fixture and builds the index."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    assert len(index.rows) == 10
    assert ("wilkesboro", "P") in index.by_name_and_class
    assert ("wilkes", "A") in index.by_name_and_class
    assert ("north carolina", "A") in index.by_name_and_class
    assert ("US", "NC") in index.admin1_names
    assert index.admin1_names[("US", "NC")] == "North Carolina"


def test_resolve_three_part_match(fixture_manifest):
    """A clean three-part match (town, county, state) resolves to one row."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    row, reason, tier = resolve_place("Wilkesboro, Wilkes, North Carolina, USA", index)
    assert row is not None
    assert reason is None
    assert row.name == "Wilkesboro"
    assert row.geonameid == "4841662"
    assert row.latitude == 36.14653
    assert row.longitude == -81.1598
    # With no ladder supplied, the exact match is the only tier there is.
    assert tier is not None
    assert tier["name"] == "name_admin1_admin2"


def test_default_tier_is_the_exact_match():
    """The fallback label is the exact-match one, so a caller sees no fallback ran."""
    assert DEFAULT_TIER["name"] == "name_admin1_admin2"
    assert DEFAULT_TIER["confidence"] == "asserted"
    assert DEFAULT_TIER["method"] == "geonames_place_resolution"


def test_resolve_two_part_match(fixture_manifest):
    """A two-part match (town, state) resolves when unambiguous."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    row, reason, _tier = resolve_place("Alexandria, Virginia, USA", index)
    assert row is not None
    assert reason is None
    assert row.name == "Alexandria"
    assert row.geonameid == "4841671"


def test_resolve_county_match(fixture_manifest):
    """A county name (ending with 'County') matches an ADM2 row."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    row, reason, _tier = resolve_place("Wilkes County, North Carolina, USA", index)
    assert row is not None
    assert reason is None
    assert row.name == "Wilkes"
    assert row.feature_class == "A"
    assert row.feature_code == "ADM2"
    assert row.geonameid == "4841664"


def test_resolve_state_match(fixture_manifest):
    """A state-only place string matches an ADM1 row."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    row, reason, _tier = resolve_place("North Carolina, USA", index)
    assert row is not None
    assert reason is None
    assert row.name == "North Carolina"
    assert row.feature_class == "A"
    assert row.feature_code == "ADM1"


def test_resolve_ambiguous_refuses(fixture_manifest):
    """An ambiguous name (two Springfields) must not resolve."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    row, reason, _tier = resolve_place("Springfield", index)
    assert row is None
    assert reason is not None
    assert "ambiguous" in reason.lower()


def test_resolve_absent_place(fixture_manifest):
    """A place not in the dump returns None with a reason."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    row, reason, _tier = resolve_place("Nowhere, Oklahoma, USA", index)
    assert row is None
    assert reason is not None
    assert "not found" in reason.lower()


def test_resolve_places_builds_assertions(fixture_manifest):
    """resolve_places builds has_coordinate assertions for resolved places."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    places = [
        {"place_id": "p1", "name": "Wilkesboro, Wilkes, North Carolina, USA"},
        {"place_id": "p2", "name": "Alexandria, Virginia, USA"},
        {"place_id": "p3", "name": "Nowhere, Oklahoma, USA"},
    ]
    result = resolve_places(places, index, manifest)
    assert len(result.assertions) == 2
    assert len(result.skipped) == 1
    # Check the assertion shape
    assertion = result.assertions[0]
    assert assertion["subject_id"] == "p1"
    assert assertion["predicate"] == "has_coordinate"
    assert "36.14653" in assertion["object_id"]
    assert assertion["source_id"] == "geonames"
    assert "geonames.org/4841662" in assertion["source_record_id"]
    assert assertion["method"] == "geonames_place_resolution"


def test_idempotent_insert_does_not_duplicate(fixture_manifest, tmp_path):
    """Re-running resolve_places and inserting must not duplicate assertions."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    places = [{"place_id": "p1", "name": "Wilkesboro, Wilkes, North Carolina, USA"}]
    result = resolve_places(places, index, manifest)

    path = tmp_path / "gn_idem.duckdb"
    conn = duckdb.connect(str(path))
    try:
        conn.execute(ddl())
        # Insert a place row first
        conn.execute(
            "INSERT INTO place (place_id, name) VALUES (?, ?)",
            ["p1", "Wilkesboro, Wilkes, North Carolina, USA"],
        )
        insert(conn, result, "geonames")
        count1 = conn.execute("SELECT count(*) FROM assertion").fetchone()[0]
        # Re-run
        result2 = resolve_places(places, index, manifest)
        insert(conn, result2, "geonames")
        count2 = conn.execute("SELECT count(*) FROM assertion").fetchone()[0]
        assert count1 == count2 == 1
    finally:
        conn.close()


def test_deterministic_output(fixture_manifest):
    """Same input must produce the same output (same assertion_id)."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    places = [{"place_id": "p1", "name": "Wilkesboro, Wilkes, North Carolina, USA"}]
    result1 = resolve_places(places, index, manifest)
    result2 = resolve_places(places, index, manifest)
    assert len(result1.assertions) == len(result2.assertions) == 1
    # The assertion_id is a hash of (subject, predicate, object, source), so it must match
    assert result1.assertions[0]["assertion_id"] == result2.assertions[0]["assertion_id"]
    assert result1.assertions[0]["object_id"] == result2.assertions[0]["object_id"]


def test_load_dump_refuses_when_cache_absent(tmp_path):
    """The adapter must refuse with a clear message when the cache is absent."""
    manifest_path = tmp_path / "geonames.yaml"
    manifest_path.write_text(
        f"""id: geonames
title: GeoNames
kind: source
provider: GeoNames
acquisition:
  method: bulk_download
  urls: []
  bulk_dump:
    country_file: US.zip
    admin1_file: admin1CodesASCII.txt
    admin2_file: admin2Codes.txt
    feature_classes: [P, A]
  cache_dir: {tmp_path / "nonexistent"}
  auth: none
  size_estimate: test
  refresh: daily
coverage:
  dates: present
  places: US
  entities: [place]
licence:
  status: open
  id: cc-by-4.0
  url: https://www.geonames.org/copyright.html
  note: test
schema:
  entity: []
  coordinate_predicate: has_coordinate
  confidence: asserted
  method: geonames_place_resolution
joins: []
provenance:
  required: true
  record_pointer: GeoNames URL
  record_url_template: "https://www.geonames.org/{{geonames_id}}"
""",
        encoding="utf-8",
    )
    manifest = load_manifest(manifest_path)
    with pytest.raises(FileNotFoundError, match="cache directory"):
        load_dump(manifest)


def test_parse_place_string_recognizes_long_form_country():
    """'United States of America' is a country tail, not a state name."""
    parsed = _parse_place_string("Wilkesboro, Wilkes, North Carolina, United States of America")
    assert parsed["name"] == "Wilkesboro"
    assert parsed["admin2_parts"] == ["Wilkes"]
    assert parsed["admin1"] == "North Carolina"
    assert parsed["country"] == "United States of America"
    assert parsed["country_code"] == "US"


def test_parse_place_string_dedupes_repeated_middle_parts():
    """GEDCOM repeats the place name as its own county; keep one copy."""
    parsed = _parse_place_string("Montgomery, Montgomery, Montgomery, Alabama, USA")
    assert parsed["name"] == "Montgomery"
    assert parsed["admin2_parts"] == ["Montgomery"]
    assert parsed["admin1"] == "Alabama"


def test_parse_place_string_keeps_distinct_middle_parts():
    """Distinct middle parts are kept as a list, not glued into one string."""
    parsed = _parse_place_string("Everett, Everett, Snohomish, Washington, USA")
    assert parsed["admin2_parts"] == ["Everett", "Snohomish"]
    assert parsed["admin1"] == "Washington"


def test_resolve_any_middle_part_matches_county(fixture_manifest):
    """When the string names several middle parts, any of them may match the county."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    row, reason, _tier = resolve_place("Wilkesboro, Wilkesboro, Wilkes, North Carolina, USA", index)
    assert row is not None
    assert reason is None
    assert row.name == "Wilkesboro"
    assert row.geonameid == "4841662"


def test_resolve_long_form_country_tail(fixture_manifest):
    """A long-form country tail resolves the same as 'USA'."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    row, reason, _tier = resolve_place(
        "Wilkesboro, Wilkes, North Carolina, United States of America", index
    )
    assert row is not None
    assert reason is None
    assert row.geonameid == "4841662"


def test_resolve_non_us_place_says_which_country(fixture_manifest):
    """A place in a country whose dump is not loaded fails with that reason."""
    manifest = load_manifest(fixture_manifest)
    index = load_dump(manifest)
    row, reason, _tier = resolve_place("Amsterdam, Noord-Holland, Nederland", index)
    assert row is None
    assert "NL" in reason
    assert "not found" not in reason


def test_summarise_skips_groups_by_cause():
    """Skipped places are counted by failure category, not printed one by one."""
    skipped = [
        {
            "place_id": "1",
            "name": "Everett, Washington",
            "reason": "place 'Everett, Washington' not found in GeoNames",
        },
        {
            "place_id": "2",
            "name": "Springfield",
            "reason": "ambiguous place 'Springfield': 2 matches (Springfield (id=1), Springfield (id=2))",
        },
        {
            "place_id": "3",
            "name": "Amsterdam, Noord-Holland, Nederland",
            "reason": "place 'Amsterdam, Noord-Holland, Nederland' is in NL, but only the US dump is loaded",
        },
        {"place_id": "4", "name": "Nowhere", "reason": "place 'Nowhere' not found in GeoNames"},
    ]
    summary = summarise_skips(skipped)
    assert summary[0] == ("name not found in GeoNames", 2)
    assert ("ambiguous: more than one candidate", 1) in summary
    assert ("place is outside the loaded country dump", 1) in summary


SHIPPED_MANIFEST = (
    Path(__file__).parent.parent / "sources" / "global" / "geospatial" / "geonames.yaml"
)


def test_shipped_manifest_declares_the_approved_ladder():
    """The shipped ladder is the four approved tiers, in order, each labelled."""
    tiers = manifest_tiers(load_manifest(SHIPPED_MANIFEST))
    assert [tier["name"] for tier in tiers] == [
        "name_admin1_admin2",
        "name_admin1",
        "name_admin2",
        "name_only",
    ]
    # The exact match keeps its old label and the strongest confidence; every
    # fallback is labelled apart from it and marked weaker.
    assert tiers[0]["method"] == "geonames_place_resolution"
    assert tiers[0]["confidence"] == "asserted"
    assert all(tier["confidence"] == "inferred" for tier in tiers[1:])
    assert len({tier["method"] for tier in tiers}) == len(tiers)


def test_manifest_without_tiers_keeps_the_exact_match_only(tmp_path):
    """A manifest that declares no ladder resolves exactly as it did before."""
    bare = _manifest_text(tmp_path / "geonames")
    tiers = manifest_tiers(yaml.safe_load(bare))
    assert [tier["name"] for tier in tiers] == [DEFAULT_TIER["name"]]
    assert tiers[0]["confidence"] == "asserted"


def test_manifest_tiers_refuse_an_unknown_tier_name():
    """A tier the adapter does not implement fails loudly, not silently."""
    manifest = {"schema": {"tiers": [{"name": "guess", "method": "m", "confidence": "inferred"}]}}
    with pytest.raises(ValueError, match="guess"):
        manifest_tiers(manifest)


def test_manifest_tiers_refuse_a_repeated_tier():
    """Declaring one tier twice is a mistake, not a second chance at it."""
    manifest = {
        "schema": {
            "tiers": [
                {"name": "name_only", "method": "m", "confidence": "inferred"},
                {"name": "name_only", "method": "m2", "confidence": "inferred"},
            ]
        }
    }
    with pytest.raises(ValueError, match="twice"):
        manifest_tiers(manifest)


def test_manifest_tiers_require_a_label_per_tier():
    """Every tier must say what it is called, or a fallback could look exact."""
    manifest = {"schema": {"tiers": [{"name": "name_only", "method": "m"}]}}
    with pytest.raises(ValueError, match="confidence"):
        manifest_tiers(manifest)


def test_ladder_leaves_the_exact_match_at_the_strictest_tier(tiered_manifest):
    """A string that matches fully is recorded at tier 1, not as a fallback."""
    manifest = load_manifest(tiered_manifest)
    index = load_dump(manifest)
    row, reason, tier = resolve_place(
        "Wilkesboro, Wilkes, North Carolina, USA", index, manifest_tiers(manifest)
    )
    assert row is not None
    assert reason is None
    assert tier is not None
    assert tier["name"] == "name_admin1_admin2"
    assert tier["confidence"] == "asserted"


def test_tier_two_matches_on_the_state_when_the_county_does_not(tiered_manifest):
    """The county in the string can be absent from the dump; the state still stands."""
    manifest = load_manifest(tiered_manifest)
    index = load_dump(manifest)
    row, reason, tier = resolve_place(
        "Yuma, Somewhere, Tennessee, USA", index, manifest_tiers(manifest)
    )
    assert row is not None
    assert reason is None
    assert row.name == "Yuma"
    assert tier is not None
    assert tier["name"] == "name_admin1"
    assert tier["confidence"] == "inferred"


def test_state_dropping_rungs_are_refused_when_the_state_resolved(tiered_manifest):
    """The ladder will not drop a state it can check the string against.

    This is the shape of both wrong matches the ladder produced on a real file: a
    place in Tennessee was the only "Yuma" once the named state was dropped. It is
    refused instead, and the reason says which rungs were not run.
    """
    manifest = load_manifest(tiered_manifest)
    index = load_dump(manifest)
    row, reason, tier = resolve_place(
        "Yuma, Henderson, Pennsylvania, USA", index, manifest_tiers(manifest)
    )
    assert row is None
    assert tier is None
    assert reason is not None
    assert "not found in GeoNames" in reason
    assert "name_admin2, name_only" in reason


def test_unqualified_name_is_already_the_strict_lookup(tiered_manifest):
    """Rung 4 recovers nothing a bare name does not already get from rung 1.

    "Heustess St" in the proposal is a name with no state and no county, and with no
    constraints to apply the strict rule IS the name-only lookup. So the rung is
    inert here, and an ambiguous bare name stays refused rather than being guessed.
    """
    manifest = load_manifest(tiered_manifest)
    index = load_dump(manifest)
    row, _reason, tier = resolve_place("Yuma", index, manifest_tiers(manifest))
    assert row is not None
    assert tier is not None
    assert tier["name"] == "name_admin1_admin2"
    ambiguous, _reason, tier = resolve_place("Springfield", index, manifest_tiers(manifest))
    assert ambiguous is None
    assert tier is None


def test_tier_applies_refuses_every_rung_that_would_contradict_the_string():
    """The guard, one line per rung, including the rung that needs a county."""
    assert _tier_applies("name_admin1_admin2", state_resolved=True, county_stated=True)
    assert _tier_applies("name_admin1", state_resolved=True, county_stated=True)
    assert not _tier_applies("name_admin1", state_resolved=False, county_stated=True)
    assert _tier_applies("name_admin2", state_resolved=False, county_stated=True)
    assert not _tier_applies("name_admin2", state_resolved=True, county_stated=True)
    assert not _tier_applies("name_admin2", state_resolved=False, county_stated=False)
    assert _tier_applies("name_only", state_resolved=False, county_stated=False)
    assert not _tier_applies("name_only", state_resolved=True, county_stated=False)
    assert not _tier_applies("name_only", state_resolved=False, county_stated=True)


def test_ladder_still_refuses_when_no_tier_is_unique(tiered_manifest):
    """A name that is ambiguous at every tier resolves to nothing, with a reason."""
    manifest = load_manifest(tiered_manifest)
    index = load_dump(manifest)
    row, reason, tier = resolve_place("Springfield", index, manifest_tiers(manifest))
    assert row is None
    assert tier is None
    assert reason is not None
    assert "ambiguous" in reason.lower()
    assert "no tier returned exactly one" in reason


def test_resolve_places_labels_each_assertion_with_the_tier_that_matched(tiered_manifest):
    """The assertion carries the tier's method and confidence, so a report can tell."""
    manifest = load_manifest(tiered_manifest)
    index = load_dump(manifest)
    places = [
        {"place_id": "p1", "name": "Wilkesboro, Wilkes, North Carolina, USA"},
        {"place_id": "p2", "name": "Yuma, Somewhere, Tennessee, USA"},
        {"place_id": "p3", "name": "Springfield"},
    ]
    result = resolve_places(places, index, manifest)
    assert len(result.assertions) == 2
    assert len(result.skipped) == 1
    exact, fallback = result.assertions
    assert exact["method"] == "geonames_place_resolution"
    assert exact["confidence"] == "asserted"
    assert fallback["method"] == "geonames_place_resolution_no_admin2"
    assert fallback["confidence"] == "inferred"
    assert exact["method"] != fallback["method"]
