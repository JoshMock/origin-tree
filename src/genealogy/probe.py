"""Tier-2 fetchability probe: check every source manifest URL.

Reads every manifest under ``sources/`` (recursive), takes each URL from
``acquisition.urls``, and issues an HTTP HEAD request with a 10-second
timeout. A 403/405/501 from HEAD is not a dead URL: fall back to a GET with
``Range: bytes=0-0`` (one byte, never the full page). Verdicts come from
:func:`_classify`: 2xx/3xx are live; 401/403/429 are live but access-controlled
(the reason is recorded); a 400 from a URL the manifest types ``api`` is
``unchecked`` - the endpoint wants a query, so the probe learned nothing either
way; 404/410/5xx and transport errors are failures that demote the source's
freshness to 'failed'.

Writes results to ``catalog/index.json`` (generated artifact). One entry per
source: id, title, licence.status, urls with {url, status, http_status,
checked_at, error}. Plus a top-level generated_at. Entries sorted by id so
the file is diff-stable.

Source freshness follows from the URL verdicts: any failure demotes it to
'failed' (badge drop), every URL answering earns 'ok', and a source the probe
could not test - no URLs declared, an unparseable manifest, or a URL left
``unchecked`` - is 'unknown'. 'unknown' is never a synonym for 'ok': nothing
there has been shown to work. Never crash the whole run on one bad manifest.

Restricted sources are probed like any other URL: the licence restricts
redistribution of data, not a HEAD request. No page body is ever downloaded.
"""

from __future__ import annotations

import datetime as _dt
import json
import urllib.error
import urllib.request
from pathlib import Path

import yaml

from genealogy.manifest import urls_of

DEFAULT_TIMEOUT = 10
USER_AGENT = "origin-tree/0.1 (genealogy data layer; contact: project maintainer)"


def _utc_now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return _dt.datetime.now(_dt.UTC).isoformat()


def _load_manifests(root: Path) -> list[tuple[Path, dict | None, str | None]]:
    """Return (path, data_or_None, error_or_None) for every manifest under root.

    A manifest that does not parse or is not a mapping is recorded with
    data=None and an error message, so the probe can continue without
    crashing on one bad file.
    """
    results = []
    for path in sorted(root.rglob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                results.append((path, None, f"{path.name} is not a mapping"))
                continue
            results.append((path, data, None))
        except Exception as exc:
            results.append((path, None, f"{type(exc).__name__}: {exc}"))
    return results


def _classify(
    code: int, gated: bool = False, declared_api: bool = False
) -> tuple[str, int, str | None]:
    """Map an HTTP status to a probe verdict. Never a plain "4xx is fine".

    Gone means gone: 404 and 410 are dead endpoints, so they demote the source
    instead of showing a fresh badge for a URL nobody can fetch. 401/403/429
    mean the host answered and access is controlled or rate-limited, which is a
    live endpoint. 2xx/3xx are live. Everything else, including 5xx, fails.

    ``gated`` says the manifest itself declares that a key or login is needed
    (``auth`` is anything but ``none``). Some key-gated APIs answer an anonymous
    request with 400 ("bad request") rather than 401 - Europeana does exactly
    that - so with ``gated`` set, a 400 also counts as reachable-but-gated. It
    still does not excuse 404/410: a gated source whose declared path is wrong
    is wrong.

    ``declared_api`` says the URL's own ``type`` is ``api``, and the manifest's
    definition of that type is "answers a program with structured records. It
    may need parameters to return JSON (loc.gov does)". So a bare 400 from an
    ``api`` URL is not a death and is not evidence of life either: Overpass
    answers 400 to the bare request the probe sends and 200 to a query, so
    calling it ``failed`` libels a working source while calling it ``ok`` would
    be a badge earned by a request that returned no records. The verdict is
    ``unchecked`` - the probe tried and learned nothing - and 404/410/5xx still
    fail, because a declared type does not excuse a wrong path.

    This is the whole judgement the probe makes, kept as one function so a test
    can pin it without touching the network.
    """
    if code in (401, 403, 429):
        return "ok", code, f"HTTP {code} (access-controlled)"
    if gated and code == 400:
        return "ok", code, "HTTP 400 (access-controlled: manifest declares auth)"
    if declared_api and code == 400:
        return (
            "unchecked",
            code,
            "HTTP 400 (not bare-checkable: the manifest types this url `api`, "
            "and an api endpoint may need a query to answer)",
        )
    if 200 <= code < 400:
        return "ok", code, None
    return "failed", code, f"HTTP {code}"


def _probe_url(
    url: str, fetch, timeout: int, gated: bool = False, declared_api: bool = False
) -> dict:
    """Probe one URL. Returns {url, status, http_status, checked_at, error}.

    The fetch function is injected so tests can monkeypatch it without
    hitting the network. ``gated`` is passed through from the manifest's
    ``auth`` field, so a request that fails only for want of a key is not
    mistaken for a dead endpoint, and ``declared_api`` from the URL entry's own
    ``type``, so an api endpoint that needs a query is not mistaken for one.
    """
    checked_at = _utc_now()
    try:
        status, http_status, error = fetch(url, timeout, gated, declared_api)
    except Exception as exc:
        return {
            "url": url,
            "status": "failed",
            "http_status": None,
            "checked_at": checked_at,
            "error": f"{type(exc).__name__}: {exc}",
        }
    return {
        "url": url,
        "status": status,
        "http_status": http_status,
        "checked_at": checked_at,
        "error": error,
    }


def _default_fetch(
    url: str, timeout: int, gated: bool = False, declared_api: bool = False
) -> tuple[str, int | None, str | None]:
    """HEAD with a one-byte Range-GET fallback. Returns (status, http_status, error).

    A refused HEAD is not a dead URL: servers and WAFs commonly answer HEAD with
    403 while GET works, so 403 joins 405/501 in falling back to
    ``Range: bytes=0-0``. That request downloads one byte, never the record, so a
    probe still cannot pull a restricted source's data down.

    Verdicts come from :func:`_classify`: 404 and 410 are dead, 401/403/429 are
    live but access-controlled, a 400 on a url the manifest types ``api`` is
    recorded ``unchecked``, 5xx and transport errors are failures.
    """
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return "ok", resp.status, None
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 405, 501):
            # HEAD refused - fall back to a one-byte Range GET
            req2 = urllib.request.Request(
                url,
                method="GET",
                headers={"User-Agent": USER_AGENT, "Range": "bytes=0-0"},
            )
            try:
                with urllib.request.urlopen(req2, timeout=timeout) as resp:
                    return "ok", resp.status, None
            except urllib.error.HTTPError as exc2:
                return _classify(exc2.code, gated, declared_api)
            except (urllib.error.URLError, TimeoutError, OSError) as exc2:
                return "failed", None, f"{type(exc2).__name__}: {exc2}"
        return _classify(exc.code, gated, declared_api)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return "failed", None, f"{type(exc).__name__}: {exc}"


def probe_sources(
    sources_root: Path,
    *,
    fetch=None,
    timeout: int = DEFAULT_TIMEOUT,
    dry_run: bool = False,
) -> dict:
    """Probe every manifest under sources_root. Returns the catalog index dict.

    The fetch function is injected so tests can monkeypatch it. When dry_run
    is True, no network calls are made and all URLs are marked 'pending'.
    """
    manifests = _load_manifests(sources_root)
    entries = []
    for path, data, error in manifests:
        if data is None:
            entries.append(
                {
                    "id": path.stem,
                    "title": None,
                    "licence": {"status": "unknown"},
                    "freshness": "unknown",
                    "urls": [],
                    "error": error,
                }
            )
            continue

        source_id = data.get("id") or path.stem
        title = data.get("title")
        licence_status = (data.get("licence") or {}).get("status", "unknown")
        acquisition = data.get("acquisition") or {}
        # A manifest that declares auth is telling the probe that a bare request
        # cannot succeed by design; that is a gate, not a dead endpoint.
        gated = str(acquisition.get("auth") or "none").lower() not in ("none", "", "null")
        # urls_of validates the shape and carries each entry's type through to the index,
        # so a reader can tell a page that answered from an endpoint that answered. A
        # malformed list is reported against the source instead of being silently skipped.
        try:
            urls = urls_of(data)
        except ValueError as exc:
            entries.append(
                {
                    "id": source_id,
                    "title": title,
                    "licence": {"status": licence_status},
                    "freshness": "unknown",
                    "urls": [],
                    "error": f"malformed acquisition.urls: {exc}",
                }
            )
            continue

        if not urls:
            entries.append(
                {
                    "id": source_id,
                    "title": title,
                    "licence": {"status": licence_status},
                    "freshness": "unknown",
                    "urls": [],
                }
            )
            continue

        # Which URL answered, and what kind of URL it was, are two facts; both ride
        # along into the index. `api` also tells the classifier that a bare 400 is
        # the endpoint asking for a query rather than a dead path.
        if dry_run:
            url_results = [
                {
                    "url": entry["url"],
                    "type": entry["type"],
                    "status": "pending",
                    "http_status": None,
                    "checked_at": None,
                    "error": None,
                }
                for entry in urls
            ]
            freshness = "unknown"
        else:
            fetcher = fetch or _default_fetch
            url_results = [
                {
                    **_probe_url(entry["url"], fetcher, timeout, gated, entry["type"] == "api"),
                    "type": entry["type"],
                }
                for entry in urls
            ]
            # Three verdicts, and only two of them are about a URL that answered:
            # a failure demotes the source whatever else happened, "every URL
            # answered" is the only route to `ok`, and anything the probe could not
            # test leaves the source `unknown` rather than crediting it with a
            # badge earned by the requests that did answer.
            statuses = {result["status"] for result in url_results}
            if "failed" in statuses:
                freshness = "failed"
            elif statuses == {"ok"}:
                freshness = "ok"
            else:
                freshness = "unknown"

        entries.append(
            {
                "id": source_id,
                "title": title,
                "licence": {"status": licence_status},
                "freshness": freshness,
                "urls": url_results,
            }
        )

    entries.sort(key=lambda e: e["id"])
    return {"generated_at": _utc_now(), "entries": entries}


def write_index(index: dict, out: Path) -> None:
    """Write the index dict to a JSON file."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(index, indent=2, sort_keys=False) + "\n", encoding="utf-8")
