"""USGenWeb Archives adapter: name search over the archive's transcriptions.

Driven by ``sources/us/cemeteries/usgenweb-cemeteries.yaml``. The manifest
carries the search URL, the query parameters, the link rule and the row cap, so
nothing here hardcodes a URL, a parameter name or a host.

The USGenWeb Archives are volunteer transcriptions, and the search returns a
link and a title for each matching file - never the burial line the name sits
in. So a hit is a lead to open and read, not evidence: the adapter emits a
``record`` for each matched transcription page and a ``name_lead`` assertion
linking the local person to it. It does not write ``person_link`` rows, because
a match in an index is not an identity.

The result page is HTML, not JSON, and its markup was never designed for a
machine. Rather than guess where the results start, the manifest declares the
one rule that tells a record apart from navigation: a result link points into
the archive proper (``results.link_host``) at a path that looks like a
state-scoped transcription (``results.link_path_regex``). The parser reads every
anchor and keeps the ones that match both. A page whose markup changes so far
that nothing matches reads as "no matches"; the module's tests pin the shape the
manifest was written against, and the first live run is the check the way it is
for every adapter whose response could not be captured offline.

Politeness is a design requirement: the site is volunteer-run, so requests are
sequential with a delay between them and a user agent that says what it is.
"""

from __future__ import annotations

import http.client
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import duckdb
import yaml

from .ingest import IngestResult, _assertion, _hash

USER_AGENT = (
    "origin-tree/0.1 (genealogy data layer; non-commercial research; contact: project maintainer)"
)
DEFAULT_TIMEOUT = 30
RETRY_PAUSE_SECONDS = 2
DEFAULT_DELAY_SECONDS = 2

_WHITESPACE_RE = re.compile(r"\s+")
_PLACEHOLDER_RE = re.compile(r"\{[a-z_]+\}")


def load_manifest(path: str | Path) -> dict:
    """Read a source manifest. Raises if it is not a mapping."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a source manifest (expected a mapping)")
    return data


def _search_block(manifest: dict) -> dict:
    search_block = manifest.get("search")
    if not isinstance(search_block, dict):
        raise ValueError("manifest declares no search: block")
    return search_block


def _base_url(search_block: dict) -> str:
    """The search URL, from ``form_url`` or ``url``. Both are manifest-declared."""
    base = str(search_block.get("form_url") or search_block.get("url") or "").strip()
    if not base:
        raise ValueError("search block declares neither form_url nor url")
    return base


def _default_row_cap(search_block: dict) -> int:
    return int(search_block.get("row_cap", 20))


def _default_delay(search_block: dict) -> int:
    return int(search_block.get("delay_seconds", DEFAULT_DELAY_SECONDS))


def build_search_url(manifest: dict, name: str, row_cap: int | None = None) -> str:
    """Assemble the search URL from the manifest and the query terms.

    Every declared placeholder is substituted; a placeholder that survives
    raises, because an endpoint asked for ``q={name}`` answers a well-formed
    page with no results, which reads exactly like "this person is not in the
    archive".
    """
    search_block = _search_block(manifest)
    base = _base_url(search_block)
    cap = _default_row_cap(search_block) if row_cap is None else row_cap
    params = dict(search_block.get("params") or {})
    substitutions = {"{name}": name, "{row_cap}": str(cap)}
    for key, value in params.items():
        if not isinstance(value, str):
            continue
        for placeholder, replacement in substitutions.items():
            value = value.replace(placeholder, replacement)
        params[key] = value
    for key, value in params.items():
        if not isinstance(value, str):
            continue
        for placeholder in _PLACEHOLDER_RE.findall(value):
            raise ValueError(
                f"search.params.{key} left the placeholder {placeholder} unsubstituted; the "
                "adapter substitutes only {name} and {row_cap}, so this would have been sent "
                "to the archive verbatim"
            )
    if not params:
        return base
    return base + "?" + urllib.parse.urlencode(params, doseq=True)


def fetch(url: str, manifest: dict, timeout: int | None = None) -> str:
    """Fetch one search page as text, retrying transport failures and giving up on the rest.

    A 4xx is the archive refusing the request, not a transient failure, so it
    raises on the first attempt; a 5xx or a dropped connection is retried.
    """
    search_block = _search_block(manifest)
    effective_timeout = (
        timeout
        if timeout is not None
        else int(search_block.get("timeout_seconds", DEFAULT_TIMEOUT))
    )
    retries = int(search_block.get("retries", 1))
    headers = {"User-Agent": str(search_block.get("user_agent", USER_AGENT))}
    last_exc: Exception | None = None
    for attempt in range(1 + retries):
        if attempt:
            time.sleep(RETRY_PAUSE_SECONDS)
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=effective_timeout) as response:
                return response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                raise OSError(f"{url} returned HTTP {exc.code}") from exc
            last_exc = exc
        except (OSError, http.client.HTTPException) as exc:
            last_exc = exc
    raise OSError(f"failed to fetch {url} after {retries + 1} attempt(s): {last_exc}")


class _AnchorParser(HTMLParser):
    """Collect every anchor's href, link text and the text immediately after it.

    Only anchors matter: the archive's result page is a list of links, and the
    surrounding prose is a snippet rather than the record. Entities are decoded
    (``convert_charrefs``) so a name is read as the page renders it.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[dict] = []
        self._current: dict | None = None
        self._last: dict | None = None
        self._capture_snippet = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "a":
            self._finish_anchor()
            self._current = {"href": dict(attrs).get("href"), "text": [], "snippet": []}
            self._capture_snippet = False
        else:
            self._capture_snippet = False

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a":
            self._finish_anchor()
            self._capture_snippet = True

    def handle_data(self, data: str) -> None:
        if self._current is not None:
            self._current["text"].append(data)
        elif self._capture_snippet and self._last is not None:
            self._last["snippet"].append(data)

    def _finish_anchor(self) -> None:
        if self._current is None:
            return
        self.anchors.append(self._current)
        self._last = self._current
        self._current = None


def _link_rules(search_block: dict) -> tuple[str, re.Pattern[str]]:
    """The declared link rule: which host and which path shape count as a record.

    Required, not defaulted. A default host or pattern would be a guess about
    the archive's layout living in Python, which is the thing the manifest layer
    exists to prevent.
    """
    rules = search_block.get("results") or {}
    host = str(rules.get("link_host") or "").strip().lower()
    path_pattern = str(rules.get("link_path_regex") or "").strip()
    if not host:
        raise ValueError("search.results.link_host is missing; say which host serves a record")
    if not path_pattern:
        raise ValueError(
            "search.results.link_path_regex is missing; say which paths are records rather than "
            "navigation"
        )
    try:
        pattern = re.compile(path_pattern)
    except re.error as exc:
        raise ValueError(f"search.results.link_path_regex is not a valid regex: {exc}") from exc
    return host, pattern


def parse_results(html: str, search_block: dict) -> list[dict]:
    """Keep the anchors that the manifest's rule identifies as transcription pages.

    A result is a link whose host is the declared archive host and whose path
    matches the declared state-scoped pattern. Navigation links and links to
    other sites are dropped. Duplicates are collapsed by absolute URL, so a page
    that renders the same link twice yields one record.
    """
    host, path_pattern = _link_rules(search_block)
    base = _base_url(search_block)
    parser = _AnchorParser()
    parser.feed(html)
    parser.close()

    hits: list[dict] = []
    seen: set[str] = set()
    for anchor in parser.anchors:
        href = str(anchor.get("href") or "").strip()
        title = _WHITESPACE_RE.sub(" ", "".join(anchor.get("text") or [])).strip()
        if not href or not title:
            continue
        if urllib.parse.urlsplit(href).scheme.lower() in ("mailto", "javascript"):
            continue
        absolute = urllib.parse.urljoin(base, href)
        parts = urllib.parse.urlsplit(absolute)
        netloc = parts.netloc.lower()
        if not (netloc == host or netloc.endswith("." + host)):
            continue
        if not path_pattern.search(parts.path):
            continue
        if absolute in seen:
            continue
        seen.add(absolute)
        snippet = _WHITESPACE_RE.sub(" ", "".join(anchor.get("snippet") or [])).strip()
        hits.append({"url": absolute, "title": title, "snippet": snippet or None})
    return hits


def _clean_name(name: str) -> str:
    """Strip GEDCOM surname markers (slashes) and collapse whitespace."""
    return " ".join(name.replace("/", " ").split())


def search_names(person: dict, conn: duckdb.DuckDBPyConnection | None = None) -> list[str]:
    """The name variants to search for.

    v0 searches for both the full name and a shorter form (first given +
    surname), because transcripts often omitted middle names.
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
        first_given = given.split()[0] if given.split() else given
        seen: set[str] = set()
        names: list[str] = []
        for name in [f"{given} {surname}", f"{first_given} {surname}"]:
            if name not in seen:
                seen.add(name)
                names.append(name)
        return names

    name = _clean_name(person.get("canonical_name") or "")
    if not name:
        return []
    return [name]


def person_from_db(conn: duckdb.DuckDBPyConnection, person_id: str) -> dict:
    """Read the person row; returns ``{person_id, canonical_name}``."""
    row = conn.execute(
        "SELECT canonical_name FROM person WHERE person_id = ?",
        [person_id],
    ).fetchone()
    if row is None:
        raise ValueError(f"no person with id {person_id}")
    return {"person_id": person_id, "canonical_name": row[0]}


def normalise(
    person: dict,
    manifest: dict,
    hits: list[dict],
    source_id: str | None = None,
) -> IngestResult:
    """Map matched search links to canonical rows. No database access.

    One ``record`` per transcription page and one ``name_lead`` assertion per
    record, each carrying the page URL as its ``source_record_id`` so the
    citation is clickable. The claim is deliberately the weak one: the adapter
    read the search result, not the transcript.
    """
    source = source_id or manifest.get("id", "usgenweb_cemeteries")
    search_block = manifest.get("search") or {}
    schema = manifest.get("schema") or {}
    predicate = schema.get("mention_predicate", "name_lead")
    confidence = schema.get("confidence", "inferred")
    method = schema.get("method", "usgenweb_archives_search_match")
    record_kind = str(search_block.get("record_kind", "transcription_page"))
    person_id = person["person_id"]

    result = IngestResult()
    seen: set[str] = set()
    # Sort for determinism: records written in a stable order regardless of response order.
    for hit in sorted(hits, key=lambda item: str(item.get("url") or "")):
        url = str(hit.get("url") or "").strip()
        if not url:
            continue
        record_id = _hash("record", source, url)
        if record_id in seen:
            continue
        seen.add(record_id)
        result.records.append(
            {
                "record_id": record_id,
                "source_id": source,
                "record_kind": record_kind,
                "record_url": url,
                "title": str(hit.get("title") or ""),
                "record_date": None,
                "snippet": hit.get("snippet"),
                "image_url": None,
                "record_key": url,
            }
        )
        assertion = _assertion(person_id, predicate, record_id, source, url, method)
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

    Sequential by design: the archive is volunteer-run and asks not to be
    hammered, so one query runs, pauses, then the next. A run that reaches the
    manifest's row cap stops there and records why, rather than reporting a
    truncated list as if it were everything the archive holds.
    """
    manifest = load_manifest(manifest_path)
    search_block = _search_block(manifest)
    person = person_from_db(conn, person_id)
    row_cap = _default_row_cap(search_block)
    delay = _default_delay(search_block)

    hits: list[dict] = []
    truncated = False
    for index, name in enumerate(search_names(person, conn)):
        if index:
            time.sleep(delay)
        url = build_search_url(manifest, name, row_cap)
        found = parse_results(fetch(url, manifest, timeout), search_block)
        if len(hits) + len(found) > row_cap:
            found = found[: row_cap - len(hits)]
            truncated = True
        hits.extend(found)
        if truncated:
            break

    result = normalise(person, manifest, hits)
    if truncated:
        result.skipped.append({"reason": "row_cap_exceeded", "cap": row_cap, "hits": len(hits)})
    return result
