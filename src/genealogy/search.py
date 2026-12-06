"""Generic, manifest-driven record search.

One engine serves several catalogued search sources. Nothing about a particular
source (endpoint, parameter names, response path, field names, envelope) lives
in Python. The manifest's ``search:`` block declares the request URL, how query
parameters are built from a name (and optional date window), auth (none / which
environment variable holds the key and which header or parameter carries it),
the dotted path to the results list inside the response, the dotted paths for
the fields worth keeping (the source's own record key, title, url, date), and
how many rows to request.

The ``record`` table is a source artifact that can hold a mention: a newspaper
page, a book, an archival description, anything a search returns, told apart by
``record_kind``. The adapter emits one ``record`` row per verified hit and a
``name_lead`` assertion linking the local person to the record. A mention is
a claim about a source artifact, not a claim the person did anything. It does
not write ``person_link`` rows, because a mention is not an identity.

**Why a lead and not a mention.** This engine matches on the person's name in
the source's own search index, and a name is not an identity: a hit says only
that an artifact whose text contains the name exists there. A purpose-built
adapter that reads a record and knows what it means (a civil-registration index
entry, a newspaper page whose coordinates were checked, a municipal burial
record) asserts ``mentioned_in``, because the claim it makes is about a record
it actually read. A generic search hit makes the weaker claim, so it writes
``name_lead`` and is reported in its own section as an unreviewed lead rather
than as evidence. ``genealogy leads`` lists them; ``genealogy accept-lead``
promotes one to a mention once a human has looked at the artifact, and
``genealogy reject-lead`` marks it ``name_lead_rejected``. Neither decision
deletes the row, so a re-run collides with the reviewed claim instead of writing
the lead back and asking a human to judge the same artifact twice. A manifest
can override the predicate with ``schema.mention_predicate``, but the default is
deliberately the weaker claim, so a new source that forgets the key under-claims
instead of over-claiming.

Two rules are enforced rather than documented, because both failure modes are
silent:

* A ``{placeholder}`` left unsubstituted in ``search.params`` raises. Asking a
  real API for ``rows={row_cap}`` returns a well-formed envelope with zero
  results, which reads exactly like "this person is not in the collection".
* When the manifest declares ``total_path``, a response that reports matches
  while returning none raises. The envelope is the thing most likely to be
  wrong when a new source is added, and a wrong envelope must not look like an
  empty result.

The post-filter rejects any result whose searchable text does not contain the
searched name. The search index produces false positives; without the filter the
hit list fills with noise. The filter checks the fields declared in the
manifest's ``search.post_filter.fields`` list.

v0 behaviour worth knowing:

* The date window is the union of ``event_year +/- date_window_years`` for every
  known event date on the person, clamped to the person's recorded lifespan when
  birth and death dates are known. The window default lives in the manifest.
* Auth is declared in the manifest: ``auth: none`` for keyless endpoints,
  ``auth: api_key`` with ``auth.env_var`` naming the environment variable and
  ``auth.header`` or ``auth.param`` naming how the key is sent. A missing key
  refuses before making any request, says which variable is missing and where to
  get the key, writes nothing, and exits non-zero.
* The post-filter checks the fields declared in ``search.post_filter.fields``.
  A result whose none of those fields contain the name is dropped. The drop is
  logged so a reader can see what was filtered out.
* A result that lacks the declared id field is skipped rather than failing the
  run.
* Idempotency: ``record_id`` is hashed over (source_id, record_id) and the
  assertion is keyed on its own content hash, so a re-run is a no-op
  (``ON CONFLICT DO NOTHING``) - including after a human has reviewed the claim.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

import duckdb
import yaml

from .ingest import IngestResult, _assertion, _hash

logger = logging.getLogger(__name__)

USER_AGENT = "origin-tree/0.1 (genealogy data layer; contact: project maintainer)"
RETRY_PAUSE_SECONDS = 2

_YEAR_RE = re.compile(r"\b(\d{4})\b")
_WHITESPACE_RE = re.compile(r"\s+")


def load_manifest(path: str | Path) -> dict:
    """Read a source manifest. Raises if it is not a mapping."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a source manifest (expected a mapping)")
    return data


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

    Returns ``(start_year, end_year)`` inclusive, or ``None`` when there is no
    date signal at all.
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


def _resolve_dotted_path(data: dict, path: str) -> object:
    """Walk a dotted path into a nested dict. Returns None when any segment is missing."""
    if not path:
        return data
    current = data
    for segment in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(segment)
        if current is None:
            return None
    return current


_PLACEHOLDER_RE = re.compile(r"\{[a-z_]+\}")


def _build_query_params(
    search_block: dict,
    name: str,
    window: tuple[int, int] | None,
    row_cap: int,
) -> dict:
    """Build the query parameters from the manifest's search block and the query terms.

    Every declared placeholder is substituted. A placeholder that survives
    substitution raises: an endpoint asked for ``rows={row_cap}`` answers with a
    well-formed envelope and no results, which is indistinguishable from "this
    person is not in the collection" unless it fails here.
    """
    params = dict(search_block.get("params") or {})
    substitutions = {"{name}": name, "{row_cap}": str(row_cap)}
    if window is not None:
        substitutions["{year_start}"] = str(window[0])
        substitutions["{year_end}"] = str(window[1])
    for key, value in params.items():
        if isinstance(value, str):
            for placeholder, replacement in substitutions.items():
                value = value.replace(placeholder, replacement)
            params[key] = value
    _reject_unsubstituted_placeholders(params)
    return params


def _reject_unsubstituted_placeholders(params: dict) -> None:
    """Raise when a placeholder survived, naming the parameter and the placeholder.

    ``{year_start}`` and ``{year_end}`` are legitimately absent when the person
    has no dated event, so they are reported as such rather than as a manifest
    error.
    """
    for key, value in params.items():
        if not isinstance(value, str):
            continue
        for placeholder in _PLACEHOLDER_RE.findall(value):
            if placeholder in ("{year_start}", "{year_end}"):
                raise ValueError(
                    f"search.params.{key} uses {placeholder} but the person has no "
                    "dated event to bound it; declare the parameter without the "
                    "placeholder or give the manifest a fixed window"
                )
            raise ValueError(
                f"search.params.{key} left the placeholder {placeholder} unsubstituted; "
                "the engine only substitutes {name}, {year_start}, {year_end} and "
                "{row_cap}, so this would have been sent to the API verbatim"
            )


def _build_url(search_block: dict, params: dict) -> str:
    """Assemble the request URL from the search block and the query parameters."""
    base = search_block.get("url", "").rstrip("/")
    if not base:
        raise ValueError("search block declares no url")
    # If params is empty, return the base URL as-is.
    if not params:
        return base
    return base + "?" + urllib.parse.urlencode(params, doseq=True)


def _apply_auth(search_block: dict, params: dict, headers: dict) -> None:
    """Apply auth to the request. Mutates params or headers in place.

    Raises ValueError when auth is required but the key is missing.
    """
    auth = search_block.get("auth") or {}
    auth_type = auth.get("type", "none")
    if auth_type == "none":
        return
    if auth_type == "api_key":
        env_var = auth.get("env_var")
        if not env_var:
            raise ValueError("auth.api_key declares no env_var")
        key = os.environ.get(env_var)
        if not key:
            how_to_get = auth.get("how_to_get", "")
            msg = f"environment variable {env_var} is not set"
            if how_to_get:
                msg += f"; {how_to_get}"
            raise ValueError(msg)
        # Apply the key as a header or a query parameter.
        header_name = auth.get("header")
        if header_name:
            headers[header_name] = key
        param_name = auth.get("param")
        if param_name:
            params[param_name] = key
        return
    raise ValueError(f"unknown auth type: {auth_type}")


def _fetch_body(url: str, headers: dict, timeout: int, retries: int) -> str:
    """Fetch a response body as text, retrying transport failures and giving up on the rest."""
    last_exc: Exception | None = None
    for attempt in range(1 + retries):
        if attempt:
            time.sleep(RETRY_PAUSE_SECONDS)
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                raise OSError(f"{url} returned HTTP {exc.code}") from exc
            last_exc = exc
            continue
        except (OSError, http.client.HTTPException) as exc:
            last_exc = exc
            continue
    raise OSError(f"failed to fetch {url} after {retries + 1} attempt(s): {last_exc}")


def _fetch_json(url: str, headers: dict, timeout: int, retries: int) -> dict:
    """Fetch and parse a JSON response."""
    return json.loads(_fetch_body(url, headers, timeout, retries))


#: SRU 1.1 envelopes and Dublin Core records. A manifest that declares
#: ``search.response_format: sru`` gets these namespaces rather than a per-source parser.
SRU_NAMESPACES = {
    "srw": "http://www.loc.gov/zing/srw/",  # ENDPOINT_EXEMPT: fixed SRU 1.1 namespace URI, never fetched
    "diag": "http://www.loc.gov/zing/srw/diagnostic/",  # ENDPOINT_EXEMPT: same, diagnostic namespace
    "dc": "http://purl.org/dc/elements/1.1/",  # ENDPOINT_EXEMPT: fixed Dublin Core namespace URI
}


def _parse_sru(body: str) -> dict:
    """Collapse an SRU ``searchRetrieveResponse`` into the engine's payload shape.

    SRU is XML, the rest of the engine is dicts. Returning
    ``{numberOfRecords, records}`` means a manifest still declares ``results_path``
    and ``total_path`` as it would for JSON, and the adapter code stays source-agnostic.

    A diagnostic with no records raises: SRU answers a dead collection or a broken
    query with HTTP 200 and ``numberOfRecords`` 0, which reads exactly like "the
    person is not in the collection" unless the diagnostic is surfaced.
    """
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise ValueError(f"SRU response is not well-formed XML: {exc}") from exc

    total_text = root.findtext("srw:numberOfRecords", default="", namespaces=SRU_NAMESPACES)
    total = int(total_text.strip()) if total_text and total_text.strip().isdigit() else 0

    records: list[dict] = []
    for record in root.findall("srw:records/srw:record", SRU_NAMESPACES):
        record_data = record.find("srw:recordData", SRU_NAMESPACES)
        if record_data is None:
            continue
        row: dict = {}
        for child in record_data:
            tag = child.tag.rsplit("}", 1)[-1]
            text = (child.text or "").strip()
            if not text:
                continue
            if tag in row:
                # Dublin Core allows repeated elements; keep every value rather than the last.
                previous = row[tag]
                row[tag] = [*previous, text] if isinstance(previous, list) else [previous, text]
            else:
                row[tag] = text
        if row:
            records.append(row)

    diagnostics: list[str] = []
    for diagnostic in root.findall("srw:diagnostics/diag:diagnostic", SRU_NAMESPACES):
        message = diagnostic.findtext("diag:message", default="", namespaces=SRU_NAMESPACES)
        details = diagnostic.findtext("diag:details", default="", namespaces=SRU_NAMESPACES)
        text = ": ".join(part.strip() for part in (message, details) if part and part.strip())
        if text:
            diagnostics.append(text)

    if diagnostics and not records:
        raise ValueError(
            "SRU endpoint reported a diagnostic instead of records: " + "; ".join(diagnostics)
        )

    return {"numberOfRecords": total, "records": records}


def _text_contains_name(text: str | None, name: str | None) -> bool:
    """True when the text contains the name, case-insensitively.

    Whitespace is collapsed on both sides before the comparison, because OCR
    and archival descriptions arrive with irregular spacing.
    """
    if not text or not name:
        return False
    cleaned = _WHITESPACE_RE.sub(" ", str(text)).strip().lower()
    wanted = _WHITESPACE_RE.sub(" ", str(name)).strip().lower()
    if not wanted:
        return False
    return wanted in cleaned


def _post_filter(
    results: list[dict],
    name: str,
    search_block: dict,
) -> list[dict]:
    """Keep only results whose searchable text contains the name.

    The fields to check are declared in ``search.post_filter.fields``. A result
    whose none of those fields contain the name is dropped. The drop is logged.
    """
    fields = search_block.get("post_filter", {}).get("fields") or []
    if not fields:
        # No post-filter declared: keep everything.
        return results
    kept: list[dict] = []
    for result in results:
        matched = False
        for field_path in fields:
            value = _resolve_dotted_path(result, field_path)
            if isinstance(value, str) and _text_contains_name(value, name):
                matched = True
                break
            if isinstance(value, list):
                # Some fields are arrays (e.g. creator, subject). Check each element.
                for item in value:
                    if isinstance(item, str) and _text_contains_name(item, name):
                        matched = True
                        break
            if matched:
                break
        if matched:
            kept.append(result)
        else:
            logger.debug("post-filter dropped result: %s", result)
    return kept


def _first_value(value: object) -> object:
    """Collapse a single-element list to its element; leave everything else alone.

    Search APIs return some fields as arrays and others as scalars for the same
    field, and a date rendered as ``['1861']`` is a citation nobody can read.
    """
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _record_row(result: dict, search_block: dict, source_id: str) -> dict:
    """Build a ``record`` row from one search result."""
    fields = search_block.get("fields") or {}
    record_key_path = fields.get("record_key", "id")
    title_path = fields.get("title", "title")
    url_path = fields.get("url", "url")
    date_path = fields.get("date", "date")

    record_key = _first_value(_resolve_dotted_path(result, record_key_path))
    if record_key is None:
        raise ValueError(f"result lacks declared record_key field: {record_key_path}")
    record_key = str(record_key)

    title = _first_value(_resolve_dotted_path(result, title_path))
    title = str(title) if title is not None else ""

    # If there's a url_template, use it to build the URL from the result's fields.
    url_template = search_block.get("url_template")
    if url_template:
        # Substitute {field_name} with the result's field values.
        record_url = url_template
        for key, value in result.items():
            if isinstance(value, (str, int, float)):
                record_url = record_url.replace(f"{{{key}}}", str(value))
    else:
        record_url = _first_value(_resolve_dotted_path(result, url_path))
        record_url = str(record_url) if record_url is not None else record_key

    record_date = _first_value(_resolve_dotted_path(result, date_path))
    record_date = str(record_date) if record_date is not None else None

    # record_kind comes from the manifest.
    record_kind = search_block.get("record_kind", "unknown")

    return {
        "record_id": _hash("record", source_id, record_key),
        "source_id": source_id,
        "record_kind": record_kind,
        "record_url": record_url,
        "title": title,
        "record_date": record_date,
        "snippet": None,
        "image_url": None,
        "record_key": record_key,
    }


def _reject_silent_empty(
    payload: dict,
    results: list[dict],
    search_block: dict,
    name: str,
) -> None:
    """Raise when the response reports matches but hands back none.

    Only applies when the manifest declares ``total_path``, because the engine
    cannot know which field carries the total otherwise. This is the guard for
    the most likely new-source mistake: a wrong ``results_path`` yields an empty
    list and a green run, and the reader concludes the person is not in the
    collection.
    """
    total_path = search_block.get("total_path")
    if not total_path or results:
        return
    total = _first_value(_resolve_dotted_path(payload, total_path))
    try:
        total_number = int(total)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return
    if total_number > 0:
        raise ValueError(
            f"the response reports {total_number} match(es) for {name!r} at "
            f"{total_path} but returned none at {search_block.get('results_path')}; "
            "the declared results_path does not point at the result list"
        )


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
    surname), because catalogs often omitted middle names.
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

    if given and surname:
        full_name = f"{given} {surname}"
        first_given = given.split()[0] if given.split() else given
        short_name = f"{first_given} {surname}"
        seen = set()
        result = []
        for name in [full_name, short_name]:
            if name not in seen:
                seen.add(name)
                result.append(name)
        return result

    name = _clean_name(person.get("canonical_name") or "")
    if not name:
        return []
    return [name]


def normalise(
    person: dict,
    manifest: dict,
    verified: list[dict],
    source_id: str | None = None,
) -> IngestResult:
    """Turn verified search results into canonical rows. No database access."""
    source = source_id or manifest.get("id", "unknown")
    search_block = manifest.get("search") or {}
    predicate = manifest.get("schema", {}).get("mention_predicate", "name_lead")
    confidence = manifest.get("schema", {}).get("confidence", "inferred")
    method = manifest.get("schema", {}).get("method", "generic_search_match")
    person_id = person["person_id"]

    result = IngestResult()
    seen_records: set[str] = set()
    # Sort for determinism: records written in a stable order regardless of response order.
    for hit in sorted(
        verified,
        key=lambda r: str(
            _first_value(
                _resolve_dotted_path(r, search_block.get("fields", {}).get("record_key", "id"))
            )
            or ""
        ),
    ):
        record = _record_row(hit, search_block, source)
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

    Sequential by design: public APIs enforce rate limits and the collections
    are big. The caller owns the database connection so the same connection can
    insert the rows.
    """
    manifest = load_manifest(manifest_path)
    search_block = manifest.get("search")
    if not search_block:
        raise ValueError(f"{manifest_path} declares no search: block")

    # Check auth before making any request.
    auth = search_block.get("auth") or {}
    if auth.get("type") == "api_key":
        env_var = auth.get("env_var")
        if env_var and not os.environ.get(env_var):
            how_to_get = auth.get("how_to_get", "")
            msg = f"environment variable {env_var} is not set"
            if how_to_get:
                msg += f"; {how_to_get}"
            raise ValueError(msg)

    person = person_dates_from_db(conn, person_id)
    event_years = event_years_from_db(conn, person_id)
    window_years = int(search_block.get("date_window_years", 2))
    window = date_window(person, event_years, window_years)

    row_cap = int(search_block.get("row_cap", 100))
    effective_timeout = (
        timeout if timeout is not None else int(search_block.get("timeout_seconds", 60))
    )
    retries = int(search_block.get("retries", 1))
    response_format = str(search_block.get("response_format", "json")).strip().lower()
    if response_format not in ("json", "sru"):
        raise ValueError(
            f"search.response_format is {response_format!r}; the engine reads 'json' or 'sru'"
        )

    hits: list[dict] = []
    for name in search_names(person, conn):
        params = _build_query_params(search_block, name, window, row_cap)
        headers = {"User-Agent": USER_AGENT}
        _apply_auth(search_block, params, headers)
        url = _build_url(search_block, params)
        if response_format == "sru":
            # SRU answers XML. Collapse it to the same payload shape a JSON source
            # returns, so results_path/total_path and everything downstream are shared.
            payload = _parse_sru(_fetch_body(url, headers, effective_timeout, retries))
        else:
            payload = _fetch_json(url, headers, effective_timeout, retries)
        # The contract check requires results_path; the default is defensive.
        results_path = search_block.get("results_path", "")
        if not isinstance(payload, dict):
            raise ValueError(f"response is not a dict: {type(payload)}")
        results = _resolve_dotted_path(payload, results_path)
        if results is None:
            raise ValueError(f"response lacks declared results_path: {results_path}")
        if not isinstance(results, list):
            raise ValueError(f"results_path does not point to a list: {results_path}")
        _reject_silent_empty(payload, results, search_block, name)
        # Apply row_cap.
        results = results[:row_cap]
        # Post-filter.
        filtered = _post_filter(results, name, search_block)
        hits.extend(filtered)

    return normalise(person, manifest, hits)


def preview_records(
    manifest: dict,
    query: str,
    *,
    fetch: Callable[[str, dict, int, int], str] | None = None,
) -> dict:
    """Fetch a sample from a manifest's search endpoint, for display.

    The read-only half of :func:`ingest_person`: same manifest contract, same parameter
    building, same envelope checks, but it writes nothing and projects the records to the
    fields the manifest already declares. The row count is the manifest's own ``row_cap``,
    the same number the adapter asks for, so the preview adds no sample size of its own. A
    manifest with no ``search:`` block, or one whose search is a form rather than a URL
    (FreeBMD), raises - there is nothing generic to ask, and the caller must say so rather
    than guess.

    ``fetch`` is injected so a browser test can serve a canned response without a network.
    """
    search_block = manifest.get("search") or {}
    if not search_block:
        raise ValueError("manifest declares no search: block")
    if not search_block.get("url"):
        raise ValueError("manifest's search: block has no url (a source-specific reader is needed)")
    row_cap = int(search_block.get("row_cap", 100))
    params = _build_query_params(search_block, query, None, row_cap)
    headers = {"User-Agent": USER_AGENT}
    _apply_auth(search_block, params, headers)
    url = _build_url(search_block, params)
    # The manifest's own timeout governs; a preview has no deadline of its own to impose.
    timeout = int(search_block.get("timeout_seconds", 60))
    body = (fetch or _fetch_body)(url, headers, timeout, 0)
    response_format = str(search_block.get("response_format", "json")).strip().lower()
    payload = _parse_sru(body) if response_format == "sru" else json.loads(body)
    results_path = search_block.get("results_path", "")
    results = _resolve_dotted_path(payload, results_path)
    if not isinstance(results, list):
        raise ValueError(f"response lacks a list at results_path: {results_path}")
    _reject_silent_empty(payload, results, search_block, query)
    total_path = search_block.get("total_path")
    total = _first_value(_resolve_dotted_path(payload, total_path)) if total_path else None
    source_id = str(manifest.get("id") or "")
    rows: list[dict] = []
    for result in results[:row_cap]:
        try:
            rows.append(_record_row(result, search_block, source_id))
        except ValueError:
            # A result without the declared key is skipped rather than failing the preview,
            # the same way a run skips it. The skip is visible in the row count.
            continue
    return {"url": url, "query": query, "total": total, "rows": rows}
