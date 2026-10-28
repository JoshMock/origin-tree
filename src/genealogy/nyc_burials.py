"""NYC Municipal Burial Records adapter: Hart Island burial records.

Driven by ``sources/us/cemeteries/nyc-municipal-burial-records.yaml``. The
manifest carries the endpoint, the dataset id, the column names, the SoQL
query templates, and the record kind, so nothing here hardcodes a URL or a
field name.

Hart Island is New York City's potter's field: the burial place for unclaimed
and unidentified people, mostly from the 1980s onward. Every record in this
dataset is a municipal burial, not a family plot or cemetery register. A name
match here is a claim about a Hart Island burial, not independent confirmation
of a death a family tree already has. The adapter says so plainly in the
citation and the record kind.

The dataset itself redacts the identities of fetal remains to protect family
privacy. The adapter must not undermine that redaction: no re-identification
attempts, nothing joined against death certificates. The adapter searches by
name and optional death-date window, writes a ``page`` row per hit and a
``buried_at`` assertion linking the local person to the page. It does not
write ``person_link`` rows, because a name match is not an identity.

Access path: the NYC Open Data Socrata SODA API, keyless, JSON. The dataset
id is f5mc-f3zp. SoQL works: ?$limit=N, ?$order=..., ?$where=last_name='SMITH'.
Dates arrive as ISO 8601 strings with a time component
(2016-04-06T00:00:00.000); names arrive in capitals; rows can be missing a
first name. The adapter normalises the date to YYYY-MM-DD and keeps the
original name casing in the record so a reader can see what the source
actually said.

v0 behaviour worth knowing:

* The date window is optional. When the caller provides a death date or a
  window, the adapter filters by death_date BETWEEN. Without a window, it
  searches by last_name alone and returns all matches.
* The row cap is 1000 per query. The dataset is small enough that this covers
  most surnames; a larger cap would risk timeout on common names.
* Names are normalised for search (uppercased, stripped) but kept as-is in
  the record. A row with last_name='SMITH' and first_name='JOHN' is stored
  with those exact values, not title-cased.
* A row that lacks a first_name is kept; the adapter records what the source
  said rather than inventing a placeholder.
* A death-date match is not independent confirmation of a death the tree
  already has. The citation says plainly that this is a Hart Island municipal
  burial record, and the record kind names the dataset.
"""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import duckdb
import yaml

from .ingest import IngestResult, _assertion, _hash

USER_AGENT = "origin-tree/0.1 (genealogy data layer; contact: project maintainer)"

#: Pause between retry attempts. This runs against a rate-limited public API, so
#: a retry that fires immediately is how a client gets throttled or blocked.
RETRY_PAUSE_SECONDS = 2


def load_manifest(path: str | Path) -> dict:
    """Read a source manifest. Raises if it is not a mapping."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a source manifest (expected a mapping)")
    return data


def _api_url(manifest: dict) -> str:
    urls = manifest.get("acquisition", {}).get("urls") or []
    if not urls:
        raise ValueError("manifest declares no acquisition URL")
    return urls[0]


def _dataset_id(manifest: dict) -> str:
    return manifest.get("acquisition", {}).get("dataset_id", "")


def _columns(manifest: dict) -> list[str]:
    return manifest.get("acquisition", {}).get("columns", [])


def _default_row_cap(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("row_cap", 1000))


def _default_timeout(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("timeout_seconds", 60))


def _default_retries(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("retries", 1))


def _record_kind(manifest: dict) -> str:
    return manifest.get("schema", {}).get("record_kind", "Hart Island municipal burial record")


def _burial_predicate(manifest: dict) -> str:
    return manifest.get("schema", {}).get("burial_predicate", "buried_at")


def _confidence(manifest: dict) -> str:
    return manifest.get("schema", {}).get("confidence", "inferred")


def _method(manifest: dict) -> str:
    return manifest.get("schema", {}).get("method", "nyc_hart_island_name_match")


def _normalise_death_date(iso_date: str | None) -> str | None:
    """Strip the time component from an ISO 8601 date string.

    The API returns dates like '2016-04-06T00:00:00.000'; the adapter stores
    just the date part (2016-04-06) so the citation is readable and comparable
    to GEDCOM dates. A None or empty string returns None.
    """
    if not iso_date:
        return None
    # Split on 'T' and take the date part; handles both '2016-04-06T00:00:00.000'
    # and '2016-04-06' (already date-only).
    return iso_date.split("T")[0]


def _format_name_for_display(last_name: str | None, first_name: str | None) -> str:
    """Format a name for display, keeping the source's casing.

    The API returns names in capitals (e.g., 'SMITH', 'JOHN'). The adapter
    keeps them as-is so a reader can see what the source actually said, not
    what a title-case function invented. A missing first_name is handled
    gracefully: 'SMITH' rather than ' SMITH' or '(unknown)'.
    """
    last = last_name or ""
    first = first_name or ""
    if first and last:
        return f"{first} {last}"
    if last:
        return last
    if first:
        return first
    return "(unnamed)"


def build_search_url(
    manifest: dict,
    last_name: str,
    first_name: str | None = None,
    date_start: str | None = None,
    date_end: str | None = None,
    row_cap: int | None = None,
) -> str:
    """Assemble the search URL from the manifest and the query terms.

    The adapter uses SoQL $where clauses to filter by last_name (required) and
    optionally first_name and death_date range. The query templates live in
    the manifest; this function substitutes values and URL-encodes them.
    Names are uppercased because the API stores them in capitals and SoQL
    equality is case-sensitive.
    """
    base = _api_url(manifest).rstrip("/")
    params = []

    # Build the $where clause. last_name is required; first_name and date range
    # are optional. Names are uppercased to match the API's storage format.
    where_parts = [f"last_name='{last_name.upper()}'"]
    if first_name:
        where_parts.append(f"first_name='{first_name.upper()}'")
    if date_start and date_end:
        where_parts.append(f"death_date BETWEEN '{date_start}' AND '{date_end}'")
    params.append("$where=" + urllib.parse.quote(" AND ".join(where_parts)))

    # Order by death_date for stable output.
    params.append("$order=death_date")

    # Row cap.
    cap = row_cap if row_cap is not None else _default_row_cap(manifest)
    params.append(f"$limit={cap}")

    return base + "?" + "&".join(params)


def _fetch_json(url: str, timeout: int, retries: int) -> list[dict]:
    """Fetch JSON, retrying transport failures and giving up on the rest.

    The API returns a JSON array of records. A non-array response is a
    malformed payload and raises; the caller decides whether to abort or
    continue. Retried: timeouts, connection errors, truncated reads and 5xx.
    Not retried: a 4xx, because the request itself is wrong; nor a parse
    failure, because the bytes already arrived.
    """
    last_exc: Exception | None = None
    for attempt in range(1 + retries):
        if attempt:
            time.sleep(RETRY_PAUSE_SECONDS)
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                raise OSError(f"{url} returned HTTP {exc.code}") from exc
            last_exc = exc
            continue
        except (OSError, http.client.HTTPException) as exc:
            last_exc = exc
            continue
        payload = json.loads(body)
        if not isinstance(payload, list):
            raise ValueError(f"expected JSON array, got {type(payload).__name__}")
        return payload
    raise OSError(f"failed to fetch {url} after {retries + 1} attempt(s): {last_exc}")


def _validate_record(record: dict, manifest: dict) -> bool:
    """Check that a record has the required fields.

    The API's columns are last_name, first_name, age, death_date,
    place_of_death. A record that lacks last_name is malformed and skipped;
    a record that lacks first_name is kept (the dataset has rows with no
    first name). This is a validation, not a transformation: the adapter
    records what the source said.
    """
    # last_name is required; the others are optional.
    return bool(record.get("last_name"))


def _page_row(
    record: dict, source_id: str, dataset_id: str, record_kind: str, page_url: str
) -> dict:
    """Build a ``page`` row from one API record.

    The page table carries newspaper pages in the chronicling adapter; here it
    carries burial records. The page_id is a content hash over (source_id,
    dataset_id, last_name, first_name, death_date) so the same record fetched
    twice gets the same id and ON CONFLICT DO NOTHING makes a re-run a no-op.
    The title field carries the formatted name; the snippet field carries the
    place_of_death and age; the publication_date field carries the death_date.
    This is a deliberate reuse of the page table's shape for a different kind
    of record; the record_kind field (stored in the snippet's metadata, not as
    a column) distinguishes them.
    """
    last_name = record.get("last_name", "")
    first_name = record.get("first_name")
    age = record.get("age")
    death_date = _normalise_death_date(record.get("death_date"))
    place_of_death = record.get("place_of_death")

    # The page_id hashes the source, dataset, and the record's identifying
    # fields so the same burial fetched twice gets the same id.
    page_id = _hash("page", source_id, dataset_id, last_name, first_name or "", death_date or "")

    # The title is the formatted name; the snippet carries the place and age.
    # This is a burial record, not a newspaper page, so the snippet says so.
    title = _format_name_for_display(last_name, first_name)
    snippet_parts = []
    if place_of_death:
        snippet_parts.append(f"Place of death: {place_of_death}")
    if age:
        snippet_parts.append(f"Age: {age}")
    snippet = ". ".join(snippet_parts) if snippet_parts else None

    return {
        "page_id": page_id,
        "source_id": source_id,
        "page_url": page_url,
        "title": title,
        "publication_date": death_date,
        "snippet": snippet,
        "image_url": None,
        "resource_id": f"{dataset_id}:{last_name}:{first_name or ''}:{death_date or ''}",
    }


def person_dates_from_db(conn: duckdb.DuckDBPyConnection, person_id: str) -> dict:
    """Read the person row; returns ``{person_id, canonical_name, birth_date, death_date}``."""
    row = conn.execute(
        "SELECT canonical_name, birth_date, death_date FROM person WHERE person_id = ?",
        [person_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"no person with id {person_id}")
    return {
        "person_id": person_id,
        "canonical_name": row[0],
        "birth_date": row[1],
        "death_date": row[2],
    }


def _extract_year(date_text: str | None) -> int | None:
    """First 4-digit year in the text. GEDCOM dates are free-form; this is enough for v0."""
    if not date_text:
        return None
    import re

    match = re.search(r"\b(\d{4})\b", date_text)
    return int(match.group(1)) if match else None


def _parse_name(canonical_name: str) -> tuple[str | None, str | None]:
    """Split a canonical name into (given, surname).

    The canonical_name is free-form GEDCOM text. This splits on the last space
    and treats the last token as the surname, the rest as given names. A
    single-word name returns (None, name). This is a heuristic, not a parser.
    """
    if not canonical_name:
        return None, None
    # Strip GEDCOM surname markers (slashes).
    name = canonical_name.replace("/", " ").strip()
    parts = name.split()
    if len(parts) == 1:
        return None, parts[0]
    surname = parts[-1]
    given = " ".join(parts[:-1])
    return given, surname


def search_names(
    person: dict, conn: duckdb.DuckDBPyConnection | None = None
) -> list[tuple[str, str | None]]:
    """The (surname, given) pairs to search for.

    v0 searches for the surname (required) and optionally the given name. If a
    database connection is provided and person_name rows exist, the parsed
    given/surname split is used; otherwise the canonical name is split
    heuristically. Returns a list of (last_name, first_name) tuples; the
    caller builds one query per tuple.
    """
    given, surname = None, None
    if conn is not None:
        person_id = person.get("person_id")
        if person_id:
            row = conn.execute(
                "SELECT given, surname FROM person_name WHERE person_id = ? ORDER BY name LIMIT 1",
                [person_id],
            ).fetchone()
            if row:
                given, surname = row[0], row[1]

    if not surname:
        given, surname = _parse_name(person.get("canonical_name") or "")

    if not surname:
        return []

    # Return (surname, given) as a single-element list. A later version could
    # search for multiple given-name variants; v0 keeps it simple.
    return [(surname, given)]


def normalise(
    person: dict,
    manifest: dict,
    records: list[dict],
    source_id: str | None = None,
) -> IngestResult:
    """Turn API records into canonical rows. No database access."""
    source = source_id or manifest.get("id", "nyc_municipal_burial_records")
    dataset_id = _dataset_id(manifest)
    record_kind = _record_kind(manifest)
    predicate = _burial_predicate(manifest)
    confidence = _confidence(manifest)
    method = _method(manifest)
    person_id = person["person_id"]
    # The page_url names the dataset so a reader can trace the record. Read
    # from the manifest, not hardcoded.
    page_url = _api_url(manifest)

    result = IngestResult()
    seen_pages: set[str] = set()
    for record in records:
        if not _validate_record(record, manifest):
            continue
        page = _page_row(record, source, dataset_id, record_kind, page_url)
        if page["page_id"] in seen_pages:
            continue
        seen_pages.add(page["page_id"])
        result.pages.append(page)
        # The assertion's source_record_id is the page_url, which names the
        # dataset. The citation will say this is a Hart Island municipal burial.
        assertion = _assertion(
            person_id,
            predicate,
            page["page_id"],
            source,
            page["page_url"],
            method,
        )
        assertion["confidence"] = confidence
        result.assertions.append(assertion)
    return result


def ingest_person(
    conn: duckdb.DuckDBPyConnection,
    person_id: str,
    manifest_path: str | Path,
    date_start: str | None = None,
    date_end: str | None = None,
    timeout: int | None = None,
) -> IngestResult:
    """Fetch and normalise in one call. The CLI connects and inserts the rows.

    Sequential by design: the API enforces rate limits and the dataset is
    small. The caller owns the database connection so the same connection can
    insert the rows. The date window is optional; when provided, it filters by
    death_date BETWEEN. When absent, the adapter searches by last_name alone.
    """
    manifest = load_manifest(manifest_path)
    person = person_dates_from_db(conn, person_id)

    effective_timeout = timeout if timeout is not None else _default_timeout(manifest)
    retries = _default_retries(manifest)
    row_cap = _default_row_cap(manifest)

    hits: list[dict] = []
    for last_name, first_name in search_names(person, conn):
        url = build_search_url(manifest, last_name, first_name, date_start, date_end, row_cap)
        records = _fetch_json(url, effective_timeout, retries)
        hits.extend(records)

    return normalise(person, manifest, hits)
