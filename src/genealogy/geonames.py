"""GeoNames adapter: resolve place strings to coordinates via the bulk dump.

Driven by ``sources/global/geospatial/geonames.yaml``. The manifest carries the
cache directory, the dump file names, the feature classes to import, and the
matching rules, so nothing here hardcodes a URL or a file path.

Access path: the bulk download dumps (keyless, CC-BY-4.0), not the web API.
The dump is large (~71 MB for US.zip) and is fetched via an explicit
``make fetch-geonames`` target, never implicitly. The adapter refuses with a
clear message when the cache is absent - it must not silently produce zero results.

v0 scope, deliberately narrow:

* The adapter resolves place strings to coordinates by matching against the
  cached GeoNames dump. It writes ``has_coordinate`` assertions against existing
  place rows (which may have been created by GEDCOM ingest or the Wikidata adapter).
* Matching rules: parse the place string into parts (town, county, state, country),
  normalize (lowercase, strip "USA", expand state abbreviations), and look up by
  (name, admin1_code, admin2_code). If multiple matches at the same specificity,
  record nothing and report the ambiguity.
* Attribution is a licence obligation: the adapter records the GeoNames ID and URL
  as the assertion's source_record_id so the citation is clickable.
* The adapter does not create new place rows - it only adds coordinates to existing ones.
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import yaml

from .ingest import IngestResult, _assertion

#: US state abbreviations -> full names. The dump uses full names in admin1CodesASCII.txt
#: but place strings may use abbreviations. This map handles the common cases.
STATE_ABBREVS = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
    "DC": "District of Columbia",
}

#: Reverse map: full name -> abbreviation. For looking up admin1_code from a state name.
STATE_NAME_TO_CODE = {v.upper(): k for k, v in STATE_ABBREVS.items()}


def load_manifest(path: str | Path) -> dict:
    """Read a source manifest. Raises if it is not a mapping."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a source manifest (expected a mapping)")
    return data


def _cache_dir(manifest: dict) -> Path:
    """Where the cached dump lives. Read from the manifest, never hardcoded."""
    cache = manifest.get("acquisition", {}).get("cache_dir")
    if not cache:
        raise ValueError("manifest declares no acquisition.cache_dir")
    return Path(cache)


def _country_file(manifest: dict) -> str:
    """The country-specific dump filename. Read from the manifest."""
    bulk = manifest.get("acquisition", {}).get("bulk_dump", {})
    return bulk.get("country_file", "US.zip")


def _admin1_file(manifest: dict) -> str:
    """The admin1 codes filename. Read from the manifest."""
    bulk = manifest.get("acquisition", {}).get("bulk_dump", {})
    return bulk.get("admin1_file", "admin1CodesASCII.txt")


def _admin2_file(manifest: dict) -> str:
    """The admin2 codes filename. Read from the manifest."""
    bulk = manifest.get("acquisition", {}).get("bulk_dump", {})
    return bulk.get("admin2_file", "admin2CodesASCII.txt")


def _feature_classes(manifest: dict) -> list[str]:
    """Which feature classes to import. Read from the manifest."""
    bulk = manifest.get("acquisition", {}).get("bulk_dump", {})
    return bulk.get("feature_classes", ["P", "A"])


def _record_url_template(manifest: dict) -> str:
    """The URL template for building GeoNames record URLs. Read from the manifest."""
    template = manifest.get("provenance", {}).get("record_url_template")
    if not template:
        raise ValueError(
            "manifest declares no provenance.record_url_template - "
            "the adapter cannot build citation URLs without it"
        )
    return template


@dataclass
class GeoNamesRow:
    """One row from the GeoNames dump."""

    geonameid: str
    name: str
    asciiname: str
    latitude: float
    longitude: float
    feature_class: str
    feature_code: str
    country_code: str
    admin1_code: str
    admin2_code: str
    population: int | None = None


@dataclass
class GeoNamesIndex:
    """In-memory index of the GeoNames dump, keyed for fast lookup."""

    rows: list[GeoNamesRow] = field(default_factory=list)
    # Index: (name_lower, feature_class) -> list of row indices
    by_name_and_class: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    # Admin code mappings: (country_code, admin1_code) -> name
    admin1_names: dict[tuple[str, str], str] = field(default_factory=dict)
    # Admin2 mappings: (country_code, admin1_code, admin2_code) -> name
    admin2_names: dict[tuple[str, str, str], str] = field(default_factory=dict)
    # Reverse admin1: name_upper -> admin1_code (for US)
    admin1_code_by_name: dict[str, str] = field(default_factory=dict)


def load_dump(manifest: dict) -> GeoNamesIndex:
    """Load the cached GeoNames dump into memory. Raises if the cache is absent.

    The dump is tab-delimited UTF-8. We filter by feature_class (P for populated
    places, A for admin divisions) to keep the import tractable. The full dump
    has 12M+ rows; filtering keeps it to a few hundred thousand.
    """
    cache = _cache_dir(manifest)
    if not cache.exists():
        raise FileNotFoundError(
            f"GeoNames cache directory {cache} does not exist. "
            f"Run `make fetch-geonames` to download the dump."
        )
    country_file = cache / _country_file(manifest)
    if not country_file.exists():
        raise FileNotFoundError(
            f"GeoNames dump {country_file} does not exist. "
            f"Run `make fetch-geonames` to download it."
        )
    admin1_file = cache / _admin1_file(manifest)
    admin2_file = cache / _admin2_file(manifest)
    feature_classes = set(_feature_classes(manifest))

    index = GeoNamesIndex()

    # Load the country dump from the zip file
    with zipfile.ZipFile(country_file, "r") as zf:
        # The zip contains one text file with the same name as the zip (minus .zip)
        txt_name = country_file.stem + ".txt"
        with zf.open(txt_name) as f:
            # Wrap bytes in TextIOWrapper for csv.reader
            text_f = io.TextIOWrapper(f, encoding="utf-8")
            # Tab-delimited, no header
            reader = csv.reader(text_f, delimiter="\t")
            for row in reader:
                if len(row) < 19:
                    continue
                feature_class = row[6]
                if feature_class not in feature_classes:
                    continue
                try:
                    lat = float(row[4])
                    lon = float(row[5])
                except (ValueError, IndexError):
                    continue
                try:
                    pop = int(row[14]) if row[14] else None
                except (ValueError, IndexError):
                    pop = None
                gn_row = GeoNamesRow(
                    geonameid=row[0],
                    name=row[1],
                    asciiname=row[2],
                    latitude=lat,
                    longitude=lon,
                    feature_class=feature_class,
                    feature_code=row[7],
                    country_code=row[8],
                    admin1_code=row[10],
                    admin2_code=row[11],
                    population=pop,
                )
                idx = len(index.rows)
                index.rows.append(gn_row)
                key = (gn_row.name.lower(), feature_class)
                if key not in index.by_name_and_class:
                    index.by_name_and_class[key] = []
                index.by_name_and_class[key].append(idx)

    # Load admin1 codes
    if admin1_file.exists():
        with admin1_file.open("r", encoding="utf-8") as f:
            reader = csv.reader(f, delimiter="\t")
            for row in reader:
                if len(row) < 2:
                    continue
                # Format: "US.NC\tNorth Carolina\t..."
                code_parts = row[0].split(".")
                if len(code_parts) >= 2:
                    country = code_parts[0]
                    admin1 = code_parts[1]
                    name = row[1]
                    index.admin1_names[(country, admin1)] = name
                    if country == "US":
                        index.admin1_code_by_name[name.upper()] = admin1

    # Load admin2 codes
    if admin2_file.exists():
        with admin2_file.open("r", encoding="utf-8") as f:
            reader = csv.reader(f, delimiter="\t")
            for row in reader:
                if len(row) < 2:
                    continue
                # Format: "US.NC.193\tWilkes\t..."
                code_parts = row[0].split(".")
                if len(code_parts) >= 3:
                    country = code_parts[0]
                    admin1 = code_parts[1]
                    admin2 = code_parts[2]
                    name = row[1]
                    index.admin2_names[(country, admin1, admin2)] = name

    return index


def _normalize_state(state: str) -> str | None:
    """Normalize a state name or abbreviation to title case full name.

    Returns None if the state cannot be normalized.
    """
    state = state.strip()
    if not state:
        return None
    # Check if it's an abbreviation
    upper = state.upper()
    if upper in STATE_ABBREVS:
        return STATE_ABBREVS[upper]
    # Check if it's already a full name (case-insensitive)
    # STATE_NAME_TO_CODE has uppercase keys, so we look up the abbreviation
    # and return the title-case form from STATE_ABBREVS
    if upper in STATE_NAME_TO_CODE:
        abbrev = STATE_NAME_TO_CODE[upper]
        return STATE_ABBREVS[abbrev]
    return None


#: Country tail -> ISO 3166-1 alpha-2. GEDCOM writes the country in prose while
#: the bulk dumps are keyed by ISO code, so the tail has to be translated before
#: it can be used. Long forms matter: "United States of America" is as common as
#: "USA" in real files and used to be mistaken for a state name.
_COUNTRY_CODES = {
    "USA": "US",
    "US": "US",
    "UNITED STATES": "US",
    "UNITED STATES OF AMERICA": "US",
    "NETHERLANDS": "NL",
    "NEDERLAND": "NL",
    "THE NETHERLANDS": "NL",
}


def _parse_place_string(place: str) -> dict:
    """Parse a place string into components.

    Returns a dict with keys: name, admin2_parts, admin1, country,
    country_code. Any component may be None if not present.

    Examples:
    - "Wilkesboro, Wilkes, North Carolina, USA" -> name=Wilkesboro, admin2_parts=[Wilkes], admin1=North Carolina
    - "Wilkes County, North Carolina, USA" -> name=Wilkes County, admin1=North Carolina
    - "North Carolina, USA" -> admin1=North Carolina
    - "Montgomery, Montgomery, Alabama, United States of America" -> name=Montgomery, admin2_parts=[Montgomery], admin1=Alabama
    """
    parts = [p.strip() for p in place.split(",") if p.strip()]
    # Remove country if present
    country = None
    country_code = None
    if parts and parts[-1].upper() in _COUNTRY_CODES:
        country = parts.pop()
        country_code = _COUNTRY_CODES[country.upper()]

    empty = {
        "name": None,
        "admin2_parts": [],
        "admin1": None,
        "country": country,
        "country_code": country_code,
    }

    if not parts:
        return empty

    if len(parts) == 1:
        # Just a state or country
        return {**empty, "admin1": parts[0]}

    if len(parts) == 2:
        # [name, state] or [county, state]
        return {**empty, "name": parts[0], "admin1": parts[1]}

    # 3+ parts: [name, middle..., state]
    # The last part is the state, the first is the name. The middle parts are
    # admin2 names, but GEDCOM routinely repeats the place name as its own
    # county ("Montgomery, Montgomery, Alabama"), so keep them as a list and
    # match against any of them instead of gluing them into one string.
    name = parts[0]
    admin1 = parts[-1]
    middle: list[str] = []
    for part in parts[1:-1]:
        if not middle or part.lower() != middle[-1].lower():
            middle.append(part)
    return {
        **empty,
        "name": name,
        "admin2_parts": middle,
        "admin1": admin1,
    }


def _is_county_name(name: str) -> bool:
    """True if the name looks like a county (ends with 'County', 'Parish', etc.)."""
    if not name:
        return False
    lower = name.lower()
    return lower.endswith((" county", " parish", " borough", " census area"))


def _strip_county_suffix(name: str) -> str:
    """Strip 'County', 'Parish', etc. from the end of a name."""
    if not name:
        return name
    for suffix in (" County", " Parish", " Borough", " Census Area"):
        if name.lower().endswith(suffix.lower()):
            return name[: -len(suffix)]
    return name


def resolve_place(
    place_string: str,
    index: GeoNamesIndex,
    country_code: str = "US",
) -> tuple[GeoNamesRow | None, str | None]:
    """Resolve a place string to a GeoNames row.

    Returns (row, reason) where row is the matched GeoNamesRow or None, and
    reason is a human-readable explanation (None on success, error message on failure).

    Matching rules:
    1. Parse the place string into components
    2. Normalize the state name
    3. Look up by (name, feature_class) and filter by admin1/admin2
    4. If multiple matches, refuse (ambiguity)
    5. If no matches, return None with a reason
    """
    if not place_string or not place_string.strip():
        return None, "empty place string"

    parsed = _parse_place_string(place_string)
    name = parsed["name"]
    admin1_name = parsed["admin1"]
    admin2_parts = parsed["admin2_parts"]

    # A place outside the loaded dump cannot be resolved no matter how well it
    # parses. Say so, rather than reporting "not found" and implying a data gap.
    parsed_country = parsed["country_code"] or country_code
    if parsed_country != country_code:
        return (
            None,
            f"place {place_string!r} is in {parsed_country}, but only the "
            f"{country_code} dump is loaded",
        )

    # Normalize state
    admin1_code = None
    if admin1_name:
        normalized = _normalize_state(admin1_name)
        if normalized:
            admin1_code = index.admin1_code_by_name.get(normalized.upper())

    # If we only have a state (no name), look for ADM1
    if not name and admin1_name:
        normalized = _normalize_state(admin1_name)
        if not normalized:
            # Not a recognized state - try to match it as a name instead
            name = admin1_name
            admin1_name = None
            admin1_code = None
        else:
            # Look for ADM1 with this name
            key = (normalized.lower(), "A")
            candidates = index.by_name_and_class.get(key, [])
            matches = []
            for idx in candidates:
                row = index.rows[idx]
                if (
                    row.feature_code == "ADM1"
                    and row.country_code == country_code
                    and ((admin1_code and row.admin1_code == admin1_code) or not admin1_code)
                ):
                    matches.append(row)
            if len(matches) == 1:
                return matches[0], None
            if len(matches) > 1:
                return None, f"ambiguous state {admin1_name!r}: {len(matches)} matches"
            return None, f"state {admin1_name!r} not found in GeoNames"

    if not name:
        return None, "no name in place string"

    # Determine feature class to search
    # If the name ends with "County", it's an admin division
    is_county = _is_county_name(name)
    feature_class = "A" if is_county else "P"

    # Look up by (name, feature_class)
    # Try the original name first, then the stripped version if it's a county
    candidates = []
    key = (name.lower(), feature_class)
    candidates = index.by_name_and_class.get(key, [])
    if not candidates and is_county:
        # Try without the suffix
        search_name = _strip_county_suffix(name)
        key = (search_name.lower(), feature_class)
        candidates = index.by_name_and_class.get(key, [])

    # Filter by admin1_code if we have it
    matches = []
    for idx in candidates:
        row = index.rows[idx]
        if row.country_code != country_code:
            continue
        if admin1_code and row.admin1_code != admin1_code:
            continue
        # If the string names a county, at least one of its middle parts must
        # match the row's county. Any part matching is enough: "Everett,
        # Everett, Snohomish" repeats the city before naming the county.
        if admin2_parts:
            admin2_full = index.admin2_names.get((country_code, row.admin1_code, row.admin2_code))
            if admin2_full and not any(
                part.lower() in admin2_full.lower() for part in admin2_parts
            ):
                continue
        matches.append(row)

    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        names = [f"{m.name} (id={m.geonameid})" for m in matches[:5]]
        return (
            None,
            f"ambiguous place {place_string!r}: {len(matches)} matches ({', '.join(names)})",
        )
    return None, f"place {place_string!r} not found in GeoNames"


def summarise_skips(skipped: list[dict]) -> list[tuple[str, int]]:
    """Count skipped places by failure category, most frequent first.

    The reason strings name the offending place, so a run over a real file can
    print hundreds of near-identical lines. Folding each reason into a category
    makes the failure mix readable: "not found" and "outside the loaded country"
    call for completely different work.
    """
    counts: Counter[str] = Counter()
    for entry in skipped:
        reason = entry.get("reason") or ""
        if "dump is loaded" in reason:
            category = "place is outside the loaded country dump"
        elif reason.startswith("ambiguous"):
            category = "ambiguous: more than one candidate"
        elif reason.startswith("state "):
            category = "state name not in GeoNames"
        elif "not found" in reason:
            category = "name not found in GeoNames"
        elif "no name" in reason or "empty" in reason:
            category = "place string has no usable name"
        else:
            category = reason or "unknown"
        counts[category] += 1
    return counts.most_common()


def places_from_db(conn: duckdb.DuckDBPyConnection) -> list[dict]:
    """Read every place row from the database."""
    rows = conn.execute("SELECT place_id, name FROM place ORDER BY name").fetchall()
    return [{"place_id": row[0], "name": row[1]} for row in rows]


def resolve_places(
    places: list[dict],
    index: GeoNamesIndex,
    manifest: dict,
) -> IngestResult:
    """Resolve a list of place rows to coordinates and build assertions.

    Returns an IngestResult with assertions (has_coordinate) for each resolved place.
    Places that cannot be resolved are recorded in result.skipped with the reason.
    """
    source = manifest.get("id", "geonames")
    predicate = manifest.get("schema", {}).get("coordinate_predicate", "has_coordinate")
    confidence = manifest.get("schema", {}).get("confidence", "asserted")
    method = manifest.get("schema", {}).get("method", "geonames_place_resolution")
    url_template = _record_url_template(manifest)

    result = IngestResult()
    for place in places:
        place_id = place["place_id"]
        place_name = place["name"]
        row, reason = resolve_place(place_name, index)
        if row is None:
            result.skipped.append({"place_id": place_id, "name": place_name, "reason": reason})
            continue
        # Build the assertion
        coord_str = f"{row.latitude},{row.longitude}"
        geonames_url = url_template.format(geonames_id=row.geonameid)
        assertion = _assertion(
            place_id,
            predicate,
            coord_str,
            source,
            geonames_url,
            method,
        )
        assertion["confidence"] = confidence
        result.assertions.append(assertion)
    return result


def ingest_places(
    conn: duckdb.DuckDBPyConnection,
    manifest_path: str | Path,
) -> IngestResult:
    """Resolve every place in the database and return assertions.

    The caller (CLI) inserts the rows. This function does not touch the database
    beyond reading place rows.
    """
    manifest = load_manifest(manifest_path)
    index = load_dump(manifest)
    places = places_from_db(conn)
    return resolve_places(places, index, manifest)
