"""GeoNames adapter: resolve place strings to coordinates via the bulk dump.

Driven by ``sources/global/geospatial/geonames.yaml``. The manifest carries the
cache directory, the dump file names, the feature classes to import, and the
matching rules, so nothing here hardcodes a URL or a file path.

Access path: the bulk download dumps (keyless, CC-BY-4.0), not the web API.
The dump is large (~71 MB for US.zip) and is fetched via an explicit
``mise run fetch-geonames`` task, never implicitly. The adapter refuses with a
clear message when the cache is absent - it must not silently produce zero results.

v0 scope, deliberately narrow:

* The adapter resolves place strings to coordinates by matching against the
  cached GeoNames dump. It writes ``has_coordinate`` assertions against existing
  place rows (which may have been created by GEDCOM ingest or the Wikidata adapter).
* Matching rules: parse the place string into parts (town, county, state, country),
  normalize (lowercase, strip "USA", expand state abbreviations), then walk the tier
  ladder the manifest declares (``schema.tiers``), strictest first, stopping at the
  first tier that yields exactly one candidate: name+state+county, name+state,
  name+county, then the bare name. Ambiguity is never a match at any tier.
* Each tier carries its own label (a ``method`` and a ``confidence`` in the manifest),
  and the assertion records the tier that matched, so a fallback match cannot read as
  an exact one in a report or a query.
* An admin1-only string ("Vermont, USA") is an exact match, not a fallback: it is
  recorded at the strictest tier.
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
            f"Run `mise run fetch-geonames` to download the dump."
        )
    country_file = cache / _country_file(manifest)
    if not country_file.exists():
        raise FileNotFoundError(
            f"GeoNames dump {country_file} does not exist. "
            f"Run `mise run fetch-geonames` to download it."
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


#: Tier name -> which of the parsed constraints that tier applies: (state, county).
#: The four tiers issue 56 approved, and the only names a manifest may declare.
#: They are listed here, not read from the manifest, because each name *is* a
#: matching strategy; the manifest chooses which ones run, in what order, and what
#: each one is labelled. A tier name the code does not know is refused rather than
#: skipped, so a typo in a data file cannot silently disable a fallback.
TIER_CONSTRAINTS = {
    "name_admin1_admin2": (True, True),
    "name_admin1": (True, False),
    "name_admin2": (False, True),
    "name_only": (False, False),
}

#: The exact match, used when a caller holds no manifest to read a ladder from.
DEFAULT_TIER = {
    "name": "name_admin1_admin2",
    "method": "geonames_place_resolution",
    "confidence": "asserted",
}


def manifest_tiers(manifest: dict) -> list[dict]:
    """The tier ladder the manifest declares, strictest first.

    Each entry is ``{"name", "method", "confidence"}``. Every tier must carry its own
    label: the assertion records the ``method`` of the tier that matched, so a
    fallback match is visible in a report instead of looking like an exact one. A
    manifest with no ``schema.tiers`` keeps the single exact-match tier.
    """
    declared = manifest.get("schema", {}).get("tiers")
    if not declared:
        return [dict(DEFAULT_TIER)]
    tiers = []
    seen: set[str] = set()
    for entry in declared:
        if not isinstance(entry, dict):
            raise ValueError(f"schema.tiers entry is a {type(entry).__name__}; it is a mapping")
        name = entry.get("name")
        if name not in TIER_CONSTRAINTS:
            raise ValueError(
                f"schema.tiers declares {name!r}, which is not one of {', '.join(TIER_CONSTRAINTS)}"
            )
        if name in seen:
            raise ValueError(f"schema.tiers declares the tier {name!r} twice")
        seen.add(name)
        for key in ("method", "confidence"):
            if not str(entry.get(key) or "").strip():
                raise ValueError(
                    f"schema.tiers entry {name!r} declares no {key}; every tier carries "
                    "its own label so the assertion says which tier matched"
                )
        tiers.append({"name": name, "method": entry["method"], "confidence": entry["confidence"]})
    return tiers


def _tier_constraints(tier_name: str) -> tuple[bool, bool]:
    """Which constraints a tier applies, as ``(use_state, use_county)``.

    Raises for a name the code does not implement; :func:`manifest_tiers` refuses
    those earlier, so this catches a caller that built a tier dict by hand.
    """
    try:
        return TIER_CONSTRAINTS[tier_name]
    except KeyError as exc:
        raise ValueError(
            f"unknown tier {tier_name!r}; known tiers are {', '.join(TIER_CONSTRAINTS)}"
        ) from exc


def _filter_candidates(
    name: str,
    index: GeoNamesIndex,
    country_code: str,
    *,
    admin1_code: str | None = None,
    admin2_parts: list[str] | tuple[str, ...] = (),
) -> list[GeoNamesRow]:
    """Rows matching ``name`` under the constraints the caller passes.

    ``admin1_code=None`` drops the state constraint and an empty ``admin2_parts``
    drops the county one, which is how one function serves every tier: passing both
    is the strictest match the string supports, passing neither is the bare name.

    The county test is "any named part appears in the row's county", not equality:
    "Everett, Everett, Snohomish" repeats the city before naming the county, and a
    row whose county GeoNames leaves unnamed cannot be tested, so it is not excluded.
    """
    is_county = _is_county_name(name)
    feature_class = "A" if is_county else "P"
    rows = index.by_name_and_class.get((name.lower(), feature_class), [])
    if not rows and is_county:
        rows = index.by_name_and_class.get((_strip_county_suffix(name).lower(), feature_class), [])
    matches = []
    for idx in rows:
        row = index.rows[idx]
        if row.country_code != country_code:
            continue
        if admin1_code and row.admin1_code != admin1_code:
            continue
        if admin2_parts:
            admin2_full = index.admin2_names.get((country_code, row.admin1_code, row.admin2_code))
            if admin2_full and not any(
                part.lower() in admin2_full.lower() for part in admin2_parts
            ):
                continue
        matches.append(row)
    return matches


def _tier_applies(tier_name: str, *, state_resolved: bool, county_stated: bool) -> bool:
    """Whether a tier can still be more specific than the string allows.

    The proposal's rungs recover strings that state *less* than the strict rule
    needs: tier 2 for a county that is spelled differently or missing from the admin
    files, tiers 3 and 4 for a state that does not resolve to a loaded admin1 code
    ("an abbreviation or historical name") and for unqualified names. A rung that
    drops a constraint the string *did* resolve belongs to a different place than the
    one named, so it is not run: measured on a real 402-place file, both of the
    ladder's wrong matches came from exactly there - "Edmonton, Alberta, Canada"
    matched to Edmonton, Kentucky and a Montgomery, Alabama precinct matched to a
    "Precinct 7" in Illinois. Dropping an unresolvable state is a recovery; dropping a
    resolved one is a contradiction.
    """
    if tier_name == "name_admin1_admin2":
        return True
    if tier_name == "name_admin1":
        # Dropping the county needs a state to keep. With no resolved state this rung
        # is the name-only match wearing a stricter label.
        return state_resolved
    if tier_name == "name_admin2":
        # Needs a county to keep and a state it may drop, which is the case it exists
        # for; with the state unresolved the strict rule already applied this filter.
        return county_stated and not state_resolved
    if tier_name == "name_only":
        # An unqualified name: no state and no county to contradict.
        return not state_resolved and not county_stated
    return True


def resolve_place(
    place_string: str,
    index: GeoNamesIndex,
    tiers: list[dict] | None = None,
    country_code: str = "US",
) -> tuple[GeoNamesRow | None, str | None, dict | None]:
    """Resolve a place string to a GeoNames row by walking the tier ladder.

    Returns ``(row, reason, tier)``: the matched row, a human-readable reason when
    nothing matched, and the manifest tier entry that matched (``None`` on failure).

    Matching rules:
    1. Parse the place string into components
    2. Normalize the state name
    3. For each tier that still applies, strictest first, collect the candidates that
       satisfy the constraints the tier applies and stop at the first tier with exactly
       one candidate. A tier is skipped when it would drop a constraint the string
       resolved - see :func:`_tier_applies`
    4. If no tier produces exactly one, return None with a reason naming the
       narrowest tier that found anything

    ``tiers`` is the manifest's ladder (see :func:`manifest_tiers`). Called without
    one - by tests, or by a caller holding no manifest - the exact match is the only
    tier, which is the behaviour this adapter had before tiers existed.
    """
    if not place_string or not place_string.strip():
        return None, "empty place string", None

    if tiers is None:
        tiers = [DEFAULT_TIER]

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
            None,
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
            # Look for ADM1 with this name. The string named the division itself,
            # so this is an exact match and it is recorded at the strictest tier.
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
                return matches[0], None, tiers[0]
            if len(matches) > 1:
                return (
                    None,
                    f"ambiguous state {admin1_name!r}: {len(matches)} matches",
                    None,
                )
            return None, f"state {admin1_name!r} not found in GeoNames", None

    if not name:
        return None, "no name in place string", None

    # Walk the ladder. A tier that finds nothing, or finds more than one, is not a
    # match: the next tier is tried, and the ladder is declared in the manifest so
    # which fallbacks are acceptable is a data decision, not a hidden default.
    tried: list[tuple[str, list[GeoNamesRow]]] = []
    skipped_tiers: list[str] = []
    for tier in tiers:
        if not _tier_applies(
            tier["name"], state_resolved=admin1_code is not None, county_stated=bool(admin2_parts)
        ):
            skipped_tiers.append(tier["name"])
            continue
        use_admin1, use_admin2 = _tier_constraints(tier["name"])
        matches = _filter_candidates(
            name,
            index,
            country_code,
            admin1_code=admin1_code if use_admin1 else None,
            admin2_parts=admin2_parts if use_admin2 else (),
        )
        if len(matches) == 1:
            return matches[0], None, tier
        tried.append((tier["name"], matches))

    # Nothing matched. Report the narrowest tier that found any candidate: "no
    # candidate at all" and "three candidates in the county you named" call for
    # different work, and the reason string is what the skip histogram groups by.
    for tier_name, matches in tried:
        if matches:
            names = [f"{m.name} (id={m.geonameid})" for m in matches[:5]]
            return (
                None,
                f"ambiguous place {place_string!r}: {len(matches)} matches at "
                f"{tier_name} ({', '.join(names)}); no tier returned exactly one",
                None,
            )
    # Nothing matched. A tier that was skipped because it would drop something the
    # string states is named, so the reader can tell "not in GeoNames" from "not
    # looked up, because the fallback would have contradicted the string".
    note = (
        f"; the ladder's {', '.join(skipped_tiers)} rung(s) were not run because they "
        "would drop a part of the string that did resolve"
        if skipped_tiers
        else ""
    )
    return None, f"place {place_string!r} not found in GeoNames at any tier{note}", None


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
    tiers = manifest_tiers(manifest)
    url_template = _record_url_template(manifest)

    result = IngestResult()
    for place in places:
        place_id = place["place_id"]
        place_name = place["name"]
        row, reason, tier = resolve_place(place_name, index, tiers)
        if row is None or tier is None:
            result.skipped.append({"place_id": place_id, "name": place_name, "reason": reason})
            continue
        # Build the assertion. The method is the tier's label, so which rung of the
        # ladder matched travels with the claim and shows up in every report that
        # prints it; the confidence is the tier's too, because a fallback is weaker
        # evidence than the exact three-part match and must not be filed as equal.
        coord_str = f"{row.latitude},{row.longitude}"
        geonames_url = url_template.format(geonames_id=row.geonameid)
        assertion = _assertion(
            place_id,
            predicate,
            coord_str,
            source,
            geonames_url,
            tier["method"],
        )
        assertion["confidence"] = tier["confidence"]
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
