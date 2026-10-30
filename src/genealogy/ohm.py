"""OpenHistoricalMap adapter: resolve a place name as of a date to coordinates.

Driven by ``sources/global/geospatial/openhistoricalmap.yaml``. The endpoint, the
query, the timeout, the row cap, the predicate and the citation URL all come from
that file, so changing the question is a data change rather than a code change.

Why this source sits beside GeoNames: a record's place is a *historical*
geography. GeoNames answers where a name is now; OHM answers where it was, and
which boundary held it, at a date. Neither substitutes for the other, and the
adapter never falls back to present-day coordinates - a lookup that quietly
returns modern geography is the exact failure this source exists to prevent.

The limit that shapes every output here: Overpass compares date values as
strings, so a filter at ``1850`` selects the four-digit-year subset of what OHM
holds. A feature dated ``ca. 1850`` or ``1850-01-01`` sorts *after* it and is
excluded (the manifest says so beside the query). A miss is therefore reported as
a miss - "no OHM feature matched this name in this window at this date" - and
never as "this place did not exist".

What lands in the database, and what deliberately does not:

* One ``place`` row per matched element, with its coordinates and its date window.
  The element is named in the local id (``_hash("place", "openhistoricalmap",
  "<type>/<id>")``) and by the citation, not on a row of its own: there is no
  ``place_identifier`` table, and adding one is a schema change that stays Josh's.
* A ``has_coordinate`` assertion per place, citing the OHM element URL as
  ``source_record_id`` so the citation opens the map feature.
* **No link between an OHM place and a GEDCOM place string.** How a historical
  place and a record's place text become one place is decision 16 in the plan and
  still open; proposing a link here would answer it by accident.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

import yaml

from .ingest import IngestResult, _assertion, _hash, _now
from .manifest import query_url

#: Sent with every request, as the sibling adapters do. A bare urllib agent is
#: what gets a public service to rate-limit a project into silence.
USER_AGENT = "origin-tree/0.1 (genealogy data layer; contact: project maintainer)"

#: Characters that would break out of the query template's string literals, or
#: that would be read as a template placeholder. A place name is data going into
#: a query language, so it is refused rather than escaped quietly.
_UNSAFE_IN_QUERY = ('"', "{", "}", "\\")


def load_manifest(path: str | Path) -> dict:
    """Read a source manifest. Raises if it is not a mapping."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a source manifest (expected a mapping)")
    return data


def _params(manifest: dict) -> dict:
    params = manifest.get("acquisition", {}).get("params")
    if not isinstance(params, dict):
        raise ValueError("manifest declares no acquisition.params")
    return params


def query_template(manifest: dict) -> str:
    """The Overpass QL template, with its placeholders. Read, never hardcoded."""
    template = _params(manifest).get("data")
    if not template:
        raise ValueError("manifest declares no acquisition.params.data query template")
    return template


def row_cap(manifest: dict) -> int:
    """The most elements one query may return. Part of what an answer means."""
    cap = _params(manifest).get("row_cap")
    if not isinstance(cap, int) or cap < 1:
        raise ValueError("manifest declares no acquisition.params.row_cap")
    return cap


def query_timeout(manifest: dict) -> int:
    """Seconds Overpass may spend on the query."""
    seconds = _params(manifest).get("timeout")
    if not isinstance(seconds, int) or seconds < 1:
        raise ValueError("manifest declares no acquisition.params.timeout")
    return seconds


def _schema_value(manifest: dict, key: str) -> str:
    value = manifest.get("schema", {}).get(key)
    if not value:
        raise ValueError(f"manifest declares no schema.{key}")
    return value


def element_url(manifest: dict, element_type: str, element_id: str) -> str:
    """The citation URL for one element. Read from the manifest, never built here."""
    template = manifest.get("provenance", {}).get("record_url_template")
    if not template:
        raise ValueError(
            "manifest declares no provenance.record_url_template - "
            "the adapter cannot build citation URLs without it"
        )
    return template.format(element_type=element_type, ohm_id=element_id)


def render_query(manifest: dict, name: str, date: str, bbox: str, timeout: int | None) -> str:
    """Fill the manifest's template for one lookup.

    ``name`` is refused when it carries a character that would end a QL string
    literal or start a template placeholder: the value goes into a query
    language, and a name is not escaped into one.
    """
    for bad in _UNSAFE_IN_QUERY:
        if bad in name:
            raise ValueError(f"place name contains {bad!r}, which cannot go into a query")
    template = query_template(manifest)
    return template.format(
        name=name,
        date=date,
        bbox=bbox,
        timeout=query_timeout(manifest) if timeout is None else timeout,
        row_cap=row_cap(manifest),
    )


def fetch(endpoint: str, query: str, timeout: int) -> dict:
    """POST the query to the Overpass interpreter and return the parsed payload.

    Separate from :func:`resolve_place` so the tests can inject a payload: an
    adapter that can only be exercised against a live public service is not
    finished, and a test that needs the network fails when the network does.
    """
    request = urllib.request.Request(
        endpoint,
        data=query.encode("utf-8"),
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"Overpass answered HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Overpass unreachable: {exc.reason}") from exc
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        # Seen live: Overpass answers an XHTML error page when it is rate-limiting or
        # when the query is malformed, and "non-JSON" alone sends the reader hunting for
        # a parser bug. Name the two causes that actually produce this.
        hint = ""
        if body.lstrip().startswith("<"):
            hint = (
                " (an HTML error page - usually rate limiting or a rejected query; retry shortly)"
            )
        raise RuntimeError(f"Overpass answered non-JSON{hint}: {body[:200]!r}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("Overpass answered JSON that is not an object")
    return payload


def _coordinates(element: dict) -> tuple[float, float] | None:
    """A point for the element: nodes carry lat/lon, ways and relations a center."""
    center = element.get("center")
    if isinstance(center, dict):
        lat, lon = center.get("lat"), center.get("lon")
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
            return float(lat), float(lon)
        return None
    lat, lon = element.get("lat"), element.get("lon")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
        return float(lat), float(lon)
    return None


def elements_to_result(elements: list[dict], manifest: dict) -> IngestResult:
    """Turn Overpass elements into place rows and their coordinate assertions.

    Every element that can carry a claim produces a row; one that cannot is
    recorded in ``skipped`` with the reason, so a run that writes nothing says
    why instead of looking like a clean no-op. Elements are ordered by
    (type, id) before they are read, because Overpass promises no order and two
    runs of the same query should produce the same rows.
    """
    source = manifest.get("id", "openhistoricalmap")
    predicate = _schema_value(manifest, "coordinate_predicate")
    method = _schema_value(manifest, "method")
    confidence = _schema_value(manifest, "confidence")

    result = IngestResult()
    for element in sorted(elements, key=lambda e: (str(e.get("type")), str(e.get("id")))):
        element_type = element.get("type")
        element_id = element.get("id")
        tags = element.get("tags") or {}
        if not element_type or element_id is None:
            result.skipped.append({"name": tags.get("name"), "reason": "element has no type or id"})
            continue
        name = tags.get("name")
        if not name:
            result.skipped.append(
                {"name": f"{element_type}/{element_id}", "reason": "element has no name tag"}
            )
            continue
        point = _coordinates(element)
        if point is None:
            result.skipped.append(
                {"name": name, "reason": "element has no coordinates (no lat/lon or center)"}
            )
            continue

        element_key = f"{element_type}/{element_id}"
        place_id = _hash("place", source, element_key)
        # scheme = the source id, value = the element key ("node/2124708242"), because
        # an OHM id means nothing without its type: node 42 and way 42 are different
        # places. This is the form the derived place_id is built from, so the row can
        # always name the element it came from.
        result.place_identifiers.append(
            {
                "place_id": place_id,
                "scheme": source,
                "value": element_key,
                "source_id": source,
                "created_at": _now(),
            }
        )
        result.places.append(
            {
                "place_id": place_id,
                "name": name,
                "latitude": point[0],
                "longitude": point[1],
                "parent_place_id": None,
                # The element's own dates, kept as the strings OHM wrote them in:
                # "ca. 1850" is the evidence, and a parsed year would be a claim
                # the source did not make.
                "valid_from": tags.get("start_date") or None,
                "valid_to": tags.get("end_date") or None,
            }
        )
        assertion = _assertion(
            place_id,
            predicate,
            f"{point[0]},{point[1]}",
            source,
            element_url(manifest, element_type, str(element_id)),
            method,
        )
        assertion["confidence"] = confidence
        result.assertions.append(assertion)
    return result


def resolve_place(
    name: str,
    date: str,
    bbox: str,
    manifest: dict,
    timeout: int | None = None,
    fetch_fn=fetch,
) -> tuple[IngestResult, dict]:
    """Resolve one place name as of one date. Returns the rows and what was found.

    The second value is the query's own account of itself - how many elements came
    back, whether the cap cut the list short, and Overpass's ``osm3s`` block - so
    the caller can report a maybe-truncated answer as truncated instead of as
    complete. A dispatch that resolves nothing is a miss and says so.
    """
    endpoint = query_url(manifest)
    query = render_query(manifest, name, date, bbox, timeout)
    payload = fetch_fn(endpoint, query, query_timeout(manifest) if timeout is None else timeout)
    raw_elements = payload.get("elements")
    elements = raw_elements if isinstance(raw_elements, list) else []
    result = elements_to_result(elements, manifest)
    found = {
        "query": query,
        "endpoint": endpoint,
        "returned": len(elements),
        "cap": row_cap(manifest),
        "truncated": len(elements) >= row_cap(manifest),
        "copyright": (payload.get("osm3s") or {}).get("copyright"),
    }
    return result, found
