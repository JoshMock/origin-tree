"""Chronicling America adapter: name mentions in digitised US newspapers.

Driven by ``sources/chronicling-america.yaml``. The manifest carries the
endpoint, the query parameters, the date-window and row-cap defaults, and
the post-filter recipe, so nothing here hardcodes a URL or a field name.

Scope, deliberately narrow: this finds MENTIONS of a person's name in OCR
text. A mention is a claim about a newspaper page, not a claim the person
did anything. The adapter emits a ``record`` row (``record_kind:
newspaper_page``) per verified hit and a ``mentioned_in`` assertion linking the
local person to the record. It does
not extract obituaries, relationships or events; that is task 2.4 and must
not be built here. It does not write ``person_link`` rows, because a
mention is not an identity.

Access path: the modern LOC collections API, keyless, JSON via ``fo=json``.
The legacy search endpoint returns HTTP 404 and is not used. Each search
result carries a ``word_coordinates_url`` whose ``relevant_snippet`` wraps
the matched words in ``[[tag]]`` markers; fetching that is both the
post-filter (the search index matches loosely) and the citable snippet.

v0 behaviour worth knowing:

* The date window is the union of ``event_year +/- date_window_years`` for
  every known event date on the person, clamped to the person's recorded
  lifespan when birth and death dates are known. The window default lives
  in the manifest and mirrors the identity-matching threshold on purpose,
  so there is one window number in the system rather than two.
* The row cap is 160 per query, which is the API's maximum. One request
  returns the whole result set, so pagination is not a source of variance
  between runs.
* The post-filter rejects any result whose ``relevant_snippet`` does not
  contain the searched name after the ``[[tag]]`` markers are stripped.
  The search index produces false positives; without the filter the hit
  list fills with noise.
* A result that lacks ``word_coordinates_url`` is skipped rather than
  failing the run.
"""

from __future__ import annotations

import http.client
import json
import re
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

_TAG_RE = re.compile(r"\[\[tag\]\]|\[\[/tag\]\]")
_YEAR_RE = re.compile(r"\b(\d{4})\b")
_WHITESPACE_RE = re.compile(r"\s+")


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


def _default_window_years(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("date_window_years", 2))


def _default_row_cap(manifest: dict) -> int:
    # 160 is the API's maximum; it is also the fallback when a manifest omits the
    # cap, so an unconfigured source still gets the whole result set in one request.
    return int(manifest.get("acquisition", {}).get("row_cap", 160))


def _default_timeout(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("timeout_seconds", 60))


def _default_retries(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("retries", 1))


def _extract_year(date_text: str | None) -> int | None:
    """First 4-digit year in the text. GEDCOM dates are free-form; this is enough for v0."""
    if not date_text:
        return None
    match = _YEAR_RE.search(date_text)
    return int(match.group(1)) if match else None


def date_window(
    person: dict,
    event_years: list[int],
    window_years: int = 2,
) -> tuple[int, int] | None:
    """Union of event-year +/- window_years, clamped to lifespan when known.

    Returns ``(start_year, end_year)`` inclusive, or ``None`` when there is
    no date signal at all. The window is the union rather than a per-event
    list because the API takes a single ``dates=YYYY/YYYY`` filter.
    """
    if not event_years:
        return None
    start = min(event_years) - window_years
    end = max(event_years) + window_years
    birth_year = _extract_year(person.get("birth_date"))
    death_year = _extract_year(person.get("death_date"))
    if birth_year is not None:
        start = max(start, birth_year)
    if death_year is not None:
        end = min(end, death_year)
    if start > end:
        return None
    return start, end


def build_search_url(
    manifest: dict,
    name: str,
    window: tuple[int, int],
    row_cap: int | None = None,
) -> str:
    """Assemble the search URL from the manifest and the query terms."""
    base = _api_url(manifest).rstrip("/")
    params = dict(manifest.get("acquisition", {}).get("params") or {})
    params["q"] = f'"{name}"'
    params["dates"] = f"{window[0]}/{window[1]}"
    params["c"] = str(row_cap if row_cap is not None else _default_row_cap(manifest))
    return base + "/?" + urllib.parse.urlencode(params)


def _fetch_json(url: str, timeout: int, retries: int) -> dict:
    """Fetch JSON, retrying transport failures and giving up on the rest.

    Retried: timeouts, connection errors, truncated reads and 5xx. A truncated
    read (``IncompleteRead``) is the server closing the connection before the
    ``Content-Length`` was satisfied; it arrives as an ``http.client`` error
    rather than an ``OSError``, so both are caught. At the 160-row cap the
    payload is large enough that this is not hypothetical. Not retried: a 4xx,
    because the request itself is wrong and repeating it changes nothing; nor a
    parse failure, because the bytes already arrived. Loc's latency is uneven
    enough that a timeout is worth one more attempt, but a malformed URL is a bug
    here, not a flake, and retrying it would disguise that.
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
        return json.loads(body)
    raise OSError(f"failed to fetch {url} after {retries + 1} attempt(s): {last_exc}")


def _strip_tags(text: str) -> str:
    """Remove ``[[tag]]`` and ``[[/tag]]`` markers, preserving the wrapped words."""
    return _TAG_RE.sub("", text)


def _collapse_whitespace(text: str) -> str:
    """Collapse every run of whitespace to one space, and trim the ends."""
    return _WHITESPACE_RE.sub(" ", text).strip()


def snippet_mentions_name(snippet: str | None, name: str | None) -> bool:
    """True when the cleaned snippet contains the name, case-insensitively.

    The snippet is expected to wrap matched words in ``[[tag]]`` markers,
    possibly one marker per word. Stripping the markers and comparing
    case-insensitively handles both "WILLIAM WAUGH" as one tagged span
    and "WILLIAM" "WAUGH" as two adjacent tagged spans.

    Whitespace is collapsed on both sides before the comparison, because the
    snippet is OCR laid out in newspaper columns: a two-word name broken across a
    line arrives as "WILLIAM\\nWAUGH", and a literal substring test would drop a
    real mention. That failure is silent, which is the kind worth spending three
    lines to prevent.
    """
    if not snippet or not name:
        return False
    cleaned = _collapse_whitespace(_strip_tags(snippet)).lower()
    wanted = _collapse_whitespace(name).lower()
    if not wanted:
        return False
    return wanted in cleaned


def _post_filter(
    results: list[dict],
    name: str,
    manifest: dict,
    timeout: int,
    retries: int,
) -> list[tuple[dict, str | None]]:
    """For each result, fetch the word-coordinates JSON and keep only real hits.

    Returns ``(result, snippet)`` pairs. A result whose
    ``word_coordinates_url`` is missing, or whose snippet does not contain
    the name, is dropped. A fetch failure for one result does not abort
    the batch.
    """
    snippet_field = (
        manifest.get("schema", {}).get("post_filter", {}).get("snippet_field", "relevant_snippet")
    )
    kept: list[tuple[dict, str | None]] = []
    for result in results:
        coords_url = result.get("word_coordinates_url")
        if not coords_url:
            continue
        try:
            payload = _fetch_json(coords_url, timeout, retries)
        except (OSError, http.client.HTTPException):
            # A failed word-coordinates fetch means "cannot verify this hit",
            # not "no mention here". Dropping it silently is what made an
            # identical query return 20 results once and 19 the next time; the
            # API was deterministic all along. Keep the drop, but keep it here
            # rather than letting it crash the batch.
            continue
        if not isinstance(payload, dict):
            continue
        # The word-coordinates response nests the data under the segment path.
        # Look for the snippet field at the top level first, then in any nested dict.
        snippet = payload.get(snippet_field)
        if snippet is None:
            for value in payload.values():
                if isinstance(value, dict) and snippet_field in value:
                    snippet = value.get(snippet_field)
                    break
        if not snippet_mentions_name(snippet, name):
            continue
        kept.append((result, snippet))
    return kept


def _page_row(result: dict, snippet: str | None, source_id: str) -> dict:
    """Build a ``record`` row from one search result."""
    resource_id = result.get("id") or result.get("url") or ""
    page_url = result.get("url") or resource_id
    return {
        "record_id": _hash("record", source_id, resource_id),
        "source_id": source_id,
        "record_kind": "newspaper_page",
        "record_url": page_url,
        "title": result.get("title") or "",
        "record_date": result.get("date"),
        "snippet": snippet,
        "image_url": result.get("image_url"),
        "record_key": resource_id,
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


def event_years_from_db(conn: duckdb.DuckDBPyConnection, person_id: str) -> list[int]:
    """Every year mentioned in an event the person participates in."""
    rows = conn.execute(
        "SELECT e.date_start, e.date_end FROM event e "
        "JOIN participation pt ON pt.event_id = e.event_id "
        "WHERE pt.person_id = ?",
        [person_id],
    ).fetchall()
    years: set[int] = set()
    for date_start, date_end in rows:
        for text in (date_start, date_end):
            year = _extract_year(text)
            if year is not None:
                years.add(year)
    return sorted(years)


def _clean_name(name: str) -> str:
    """Strip GEDCOM surname markers (slashes) and collapse whitespace."""
    return " ".join(name.replace("/", " ").split())


def search_names(person: dict, conn: duckdb.DuckDBPyConnection | None = None) -> list[str]:
    """The name variants to search for.

    v0 searches for both the full name and a shorter form (first given +
    surname), because newspapers often omitted middle names. If a database
    connection is provided and person_name rows exist, the parsed
    given/surname split is used; otherwise the canonical name with GEDCOM
    markers stripped.
    """
    given, surname = None, None
    if conn is not None:
        person_id = person.get("person_id")
        if person_id:
            # Ordered, not a bare LIMIT 1: a person usually carries several NAME
            # records, and an unordered pick would search a different name between
            # runs on identical data.
            row = conn.execute(
                "SELECT given, surname FROM person_name WHERE person_id = ? ORDER BY name LIMIT 1",
                [person_id],
            ).fetchone()
            if row:
                given, surname = row[0], row[1]

    if given and surname:
        full_name = f"{given} {surname}"
        # Extract just the first word of given for the short form.
        first_given = given.split()[0] if given.split() else given
        short_name = f"{first_given} {surname}"
        # Return both, deduplicated.
        seen = set()
        result = []
        for name in [full_name, short_name]:
            if name not in seen:
                seen.add(name)
                result.append(name)
        return result

    # Fallback: clean the canonical name.
    name = _clean_name(person.get("canonical_name") or "")
    if not name:
        return []
    return [name]


def normalise(
    person: dict,
    manifest: dict,
    verified: list[tuple[dict, str | None]],
    source_id: str | None = None,
) -> IngestResult:
    """Turn verified search results into canonical rows. No database access."""
    source = source_id or manifest.get("id", "chronicling_america")
    predicate = manifest.get("schema", {}).get("mention_predicate", "mentioned_in")
    confidence = manifest.get("schema", {}).get("confidence", "inferred")
    method = manifest.get("schema", {}).get("method", "chronicling_america_name_match")
    person_id = person["person_id"]

    result = IngestResult()
    seen_records: set[str] = set()
    for hit, snippet in verified:
        record = _page_row(hit, snippet, source)
        if record["record_id"] in seen_records:
            continue
        seen_records.add(record["record_id"])
        result.records.append(record)
        assertion = _assertion(
            person_id,
            predicate,
            record["record_id"],
            source,
            record["record_url"],
            method,
        )
        assertion["confidence"] = confidence
        result.assertions.append(assertion)
    return result


def ingest_person(
    conn: duckdb.DuckDBPyConnection,
    person_id: str,
    manifest_path: str | Path,
    timeout: int | None = None,
) -> IngestResult:
    """Fetch and normalise in one call. The CLI connects and inserts the rows.

    Sequential by design: LOC enforces rate limits and the collection is
    big. The caller owns the database connection so the same connection
    can insert the rows.
    """
    manifest = load_manifest(manifest_path)
    person = person_dates_from_db(conn, person_id)
    event_years = event_years_from_db(conn, person_id)
    window = date_window(person, event_years, _default_window_years(manifest))
    if window is None:
        return IngestResult()

    row_cap = _default_row_cap(manifest)
    effective_timeout = timeout if timeout is not None else _default_timeout(manifest)
    retries = _default_retries(manifest)

    hits: list[tuple[dict, str | None]] = []
    for name in search_names(person, conn):
        url = build_search_url(manifest, name, window, row_cap)
        payload = _fetch_json(url, effective_timeout, retries)
        results = payload.get("results") or [] if isinstance(payload, dict) else []
        hits.extend(_post_filter(results, name, manifest, effective_timeout, retries))

    return normalise(person, manifest, hits)
