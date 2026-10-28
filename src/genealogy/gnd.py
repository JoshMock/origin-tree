"""GND adapter: authority-record lookup via the lobid-gnd JSON API.

Driven by ``sources/de/identifiers/gnd.yaml``. The manifest carries the
endpoint, the query parameters, the row cap, and the predicate/method
labels, so nothing here hardcodes a URL or a field name.

What this adapter is for, and what it is not for. GND covers people who
are notable enough to have an authority record: authors, academics,
officials, public figures. It is NOT a source of ordinary people, and it
will not corroborate a farming family in Wilkes County. What it does
provide is the identifier join the architecture keeps promising: an
external authority id for a person, plus birth and death dates and name
variants, and it is cheap, keyless, open and deterministic.

A name match against an authority record is a CANDIDATE, not a fact. The
adapter writes a ``person_identifier`` row and birth/death assertions for
each candidate it returns, but it does NOT write a ``person_link`` row.
A human decides the equivalence via ``genealogy decide``. If the person's
name is common, expect several candidates and keep them all as
candidates; that is the point of the ``match_candidate`` table, and the
adapter honours it by leaving the decision to the user.

Access path: the lobid-gnd search endpoint, keyless, JSON via
``format=json``. The URL declared in older versions of the manifest is
the human UI and returns an HTML app shell; the adapter must talk to the
search endpoint, which is what actually answers with JSON.

v0 behaviour worth knowing:

* The response shape is honest: ``dateOfBirth`` and ``dateOfDeath`` are
  arrays; ``preferredName`` may be absent; the ``member`` list may be
  empty; ``totalItems`` describes more records than the page returned.
  The adapter reports the truncation rather than pretending it saw
  everything.
* A candidate is not a link. The adapter writes identifiers and date
  assertions, but the identity decision stays with the user.
* Re-running the adapter is a no-op: the ``person_identifier`` primary
  key and the assertion content hash make a second run insert nothing
  new.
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

from .ingest import IngestResult, _assertion, _now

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


def _default_size(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("size", 10))


def _default_timeout(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("timeout_seconds", 30))


def _default_retries(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("retries", 1))


def _default_delay(manifest: dict) -> float:
    return float(manifest.get("acquisition", {}).get("delay_seconds", 0.5))


def _request_params(manifest: dict) -> dict:
    params = dict(manifest.get("acquisition", {}).get("params") or {})
    params.setdefault("format", "json")
    return params


def build_search_url(manifest: dict, name: str, size: int | None = None) -> str:
    """Assemble the search URL from the manifest and the query terms.

    The ``size`` parameter caps the page; when omitted the manifest's
    default is used. The URL is what the adapter fetches, and tests
    assert on it so the manifest stays the source of truth.
    """
    base = _api_url(manifest).rstrip("/")
    params = _request_params(manifest)
    params["q"] = name
    params["size"] = str(size if size is not None else _default_size(manifest))
    return base + "?" + urllib.parse.urlencode(params)


def _fetch_json(url: str, timeout: int, retries: int) -> dict:
    """Fetch JSON, retrying transport failures and giving up on the rest.

    Retried: timeouts, connection errors, truncated reads and 5xx. Not
    retried: a 4xx, because the request itself is wrong and repeating it
    changes nothing; nor a parse failure, because the bytes already
    arrived.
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


def _first_date(value: object) -> str | None:
    """``dateOfBirth``/``dateOfDeath`` are arrays in the lobid payload.

    The adapter takes the first entry when present, and returns ``None``
    when the field is missing or empty. A malformed value (not a string)
    is skipped rather than crashing: a bad date must not break the
    import.
    """
    if isinstance(value, list) and value:
        first = value[0]
        if isinstance(first, str) and first.strip():
            return first.strip()
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _preferred_name(member: dict) -> str | None:
    """``preferredName`` may be absent on a malformed record.

    Returns ``None`` when the field is missing or empty, so the caller
    can skip the record rather than inserting a nameless row.
    """
    name = member.get("preferredName")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return None


def _gnd_id(member: dict) -> str | None:
    gid = member.get("gndIdentifier")
    if isinstance(gid, str) and gid.strip():
        return gid.strip()
    return None


def _gnd_url(gnd_id: str, manifest: dict) -> str:
    """The clickable citation target: the D-NB info page for the record.

    The URL template lives in the manifest so the adapter does not
    hardcode an endpoint.
    """
    template = manifest.get("schema", {}).get("record_url_template")
    if not template:
        raise ValueError("manifest does not declare schema.record_url_template")
    return template.format(gnd_id=gnd_id)


def _candidate(member: dict, manifest: dict) -> dict:
    """One search result, normalised to the fields the adapter needs.

    Missing fields become ``None`` rather than being omitted, so the
    caller can render a consistent shape and the tests can assert on
    the absence of a value without guessing the key set.
    """
    gnd_id = _gnd_id(member)
    return {
        "gnd_id": gnd_id,
        "preferred_name": _preferred_name(member),
        "date_of_birth": _first_date(member.get("dateOfBirth")),
        "date_of_death": _first_date(member.get("dateOfDeath")),
        "record_url": _gnd_url(gnd_id, manifest) if gnd_id else None,
    }


def search_candidates(
    manifest: dict,
    name: str,
    size: int | None = None,
    timeout: int | None = None,
    retries: int | None = None,
) -> dict:
    """Fetch the search page and return the raw payload.

    Returns the full payload so the caller can inspect ``totalItems`` and
    decide whether the page was truncated. A network failure raises
    ``OSError``; the caller decides whether to retry or abort.
    """
    url = build_search_url(manifest, name, size)
    effective_timeout = timeout if timeout is not None else _default_timeout(manifest)
    effective_retries = retries if retries is not None else _default_retries(manifest)
    return _fetch_json(url, effective_timeout, effective_retries)


def normalise(
    payload: dict,
    manifest: dict,
    person_id: str,
    source_id: str | None = None,
) -> IngestResult:
    """Map a lobid-gnd search payload into canonical rows. No database access.

    Each member of the ``member`` list becomes:

    * a ``person_identifier`` row (scheme from the manifest, value = GND id),
    * a ``person_name`` row for the preferred name,
    * a ``birth_date`` assertion when the record carries one,
    * a ``death_date`` assertion when the record carries one,
    * a ``has_name`` assertion for the preferred name,
    * a ``has_gnd_id`` assertion so the report can show the join key.

    Members without a GND id or a preferred name are skipped and recorded
    in ``result.skipped``. The adapter does NOT write ``person_link``
    rows: a candidate is not a link, and the identity decision stays
    with the user.

    The payload's ``totalItems`` is compared against the number of
    members actually returned; when the total exceeds the page, the
    result records the truncation in ``result.skipped`` so the caller
    can surface it rather than pretending the page was complete.
    """
    source = source_id or manifest.get("id", "gnd")
    scheme = manifest.get("schema", {}).get("identifier_scheme", "gnd")
    birth_predicate = manifest.get("schema", {}).get("birth_predicate", "birth_date")
    death_predicate = manifest.get("schema", {}).get("death_predicate", "death_date")
    confidence = manifest.get("schema", {}).get("confidence", "asserted")
    method = manifest.get("schema", {}).get("method", "gnd_authority_lookup")

    result = IngestResult()
    members = payload.get("member") or []
    total_items = payload.get("totalItems")

    seen_ids: set[str] = set()
    for member in members:
        if not isinstance(member, dict):
            continue
        candidate = _candidate(member, manifest)
        gnd_id = candidate["gnd_id"]
        preferred = candidate["preferred_name"]
        if not gnd_id:
            result.skipped.append({"reason": "member has no gndIdentifier", "member": member})
            continue
        if not preferred:
            result.skipped.append({"reason": "member has no preferredName", "gnd_id": gnd_id})
            continue
        if gnd_id in seen_ids:
            continue
        seen_ids.add(gnd_id)

        record_url = candidate["record_url"]

        result.identifiers.append(
            {
                "person_id": person_id,
                "scheme": scheme,
                "value": gnd_id,
                "source_id": source,
                "created_at": _now(),
            }
        )
        result.names.append(
            {
                "person_id": person_id,
                "name": preferred,
                "given": None,
                "surname": None,
                "source_id": source,
            }
        )
        result.assertions.append(
            _assertion(person_id, "has_name", preferred, source, record_url, method)
        )
        result.assertions.append(
            _assertion(person_id, "has_gnd_id", gnd_id, source, record_url, method)
        )
        if candidate["date_of_birth"]:
            assertion = _assertion(
                person_id,
                birth_predicate,
                candidate["date_of_birth"],
                source,
                record_url,
                method,
            )
            assertion["confidence"] = confidence
            result.assertions.append(assertion)
        if candidate["date_of_death"]:
            assertion = _assertion(
                person_id,
                death_predicate,
                candidate["date_of_death"],
                source,
                record_url,
                method,
            )
            assertion["confidence"] = confidence
            result.assertions.append(assertion)

    # Truncation: totalItems describes more records than the page returned.
    # The adapter reports it rather than pretending it saw everything.
    if isinstance(total_items, int) and total_items > len(members):
        result.skipped.append(
            {
                "reason": "truncated_page",
                "total_items": total_items,
                "returned": len(members),
                "note": (
                    f"GND reports {total_items} matching records; the adapter "
                    f"received {len(members)}. Re-run with a narrower query or "
                    "a larger page to see the rest."
                ),
            }
        )

    return result


def person_name_from_db(conn: duckdb.DuckDBPyConnection, person_id: str) -> str:
    """Read the person's canonical name. Raises when the person is unknown."""
    row = conn.execute(
        "SELECT canonical_name FROM person WHERE person_id = ?", [person_id]
    ).fetchone()
    if row is None:
        raise ValueError(f"no person with id {person_id}")
    return row[0] or ""


def _clean_name(name: str) -> str:
    """Strip GEDCOM surname markers (slashes) and collapse whitespace."""
    return " ".join(name.replace("/", " ").split())


def ingest_person(
    conn: duckdb.DuckDBPyConnection,
    person_id: str,
    manifest_path: str | Path,
    timeout: int | None = None,
    size: int | None = None,
) -> IngestResult:
    """Look up one person's name in GND and load the candidates.

    The caller owns the database connection so the same connection can
    insert the rows. Sequential by design: lobid enforces rate limits,
    and the adapter honours them with a delay between requests.
    """
    from .ingest import insert

    manifest = load_manifest(manifest_path)
    name = person_name_from_db(conn, person_id)
    clean = _clean_name(name)
    if not clean:
        return IngestResult()

    delay = _default_delay(manifest)
    payload = search_candidates(manifest, clean, size=size, timeout=timeout)
    if delay:
        time.sleep(delay)
    result = normalise(payload, manifest, person_id)
    insert(conn, result, manifest.get("id", "gnd"))
    return result
