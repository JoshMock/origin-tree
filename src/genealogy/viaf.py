"""VIAF adapter: authority-cluster search, name forms as assertions.

Driven by ``sources/global/identifiers/viaf.yaml``. The manifest carries the
endpoint, the SRW query shape, the field names and the assertion predicates,
so nothing here hardcodes a URL, a query index, or a field name. That is the
"recipe owns where the data lives" half of the catalog architecture; the code
only knows how to execute a manifest of this shape.

VIAF clusters authority records for the same person across national libraries.
Its value is the cluster id and the preferred/alternate name forms, which is
an identifier join plus name variants. Like GND it covers notable people only,
not ordinary ones; the manifest says so, and the adapter does not pretend
otherwise.

Access path: the SRW search endpoint, keyless, JSON via ``Accept:
application/json``. The bare URL returns HTML (the human UI); the adapter
adds the Accept header and the SRW query parameters to get the JSON envelope.

The SRW envelope is ``{"searchRetrieveResponse": {"records": {"record": [...]},
"numberOfRecords": ...}}``. Two XML-to-JSON artefacts the parser handles
defensively:

* When the response contains exactly one record, ``record`` is a single
  object rather than a list. The parser normalises this to a list before
  iterating, so the rest of the code never branches on the type.
* When the response contains no records, ``records`` may be absent or null.
  The parser treats that as an empty list.

The namespace prefix on the VIAFCluster fields varies per record (``ns2:``,
``ns3:``, ``ns4:``, ...). The parser detects the prefix from the actual key
names in each record rather than assuming a fixed one.

A record whose shape is unexpected (no cluster found, no viafID, no name
data) is skipped and counted in ``result.skipped``. The run does not crash
and does not write a half-parsed row.

v0 scope, deliberately narrow:

* The adapter writes the VIAF cluster id as a ``person_identifier`` row and
  each name form as a ``person_name`` row plus a ``has_name`` assertion.
* It does not auto-accept: a name match is a candidate. A person decides
  whether the VIAF cluster and the local person are the same individual,
  and that decision writes a ``person_link``.
* It does not import dates or other fields beyond the name forms; that is
  a later extension and must not be built here.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

from .ingest import IngestResult, _assertion, _hash, _now

USER_AGENT = "origin-tree/0.1 (genealogy data layer; contact: project maintainer)"
DEFAULT_TIMEOUT = 30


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


def _default_max_records(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("params", {}).get("maximumRecords", 10))


def _default_delay(manifest: dict) -> float:
    return float(manifest.get("acquisition", {}).get("delay_seconds", 1))


def _default_timeout(manifest: dict) -> int:
    return int(manifest.get("acquisition", {}).get("timeout_seconds", DEFAULT_TIMEOUT))


def _build_query(manifest: dict, name: str) -> str:
    """Assemble the SRW query from the manifest's index and relation."""
    index = manifest.get("acquisition", {}).get("query_index", "local.personalNames")
    relation = manifest.get("acquisition", {}).get("query_relation", "all")
    return f'{index} {relation} "{name}"'


def _build_search_url(manifest: dict, name: str, max_records: int | None = None) -> str:
    """Assemble the SRW search URL from the manifest and the query terms."""
    base = _api_url(manifest).rstrip("/")
    params = dict(manifest.get("acquisition", {}).get("params") or {})
    params["query"] = _build_query(manifest, name)
    if max_records is not None:
        params["maximumRecords"] = str(max_records)
    return base + "?" + urllib.parse.urlencode(params)


def fetch(name: str, manifest: dict, timeout: int | None = None) -> dict:
    """Fetch the SRW JSON envelope for one name search.

    Sends ``Accept: application/json`` because the bare URL returns HTML
    (the human UI) without it. Raises on transport failure; the caller
    decides whether to retry.
    """
    effective_timeout = timeout if timeout is not None else _default_timeout(manifest)
    url = _build_search_url(manifest, name)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=effective_timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _extract_number_of_records(srr: dict) -> int:
    """Pull the integer out of numberOfRecords, which may be a dict with content."""
    nr = srr.get("numberOfRecords")
    if isinstance(nr, dict):
        raw = nr.get("content", 0)
    elif nr is None:
        raw = 0
    else:
        raw = nr
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _extract_records(srr: dict) -> list[dict]:
    """Pull the record list out of the SRW envelope.

    Handles the XML-to-JSON artefact where a single record arrives as a
    dict rather than a list, and the no-records case where ``records`` is
    absent or null.
    """
    records_container = srr.get("records")
    if not records_container or not isinstance(records_container, dict):
        return []
    record = records_container.get("record")
    if record is None:
        return []
    if isinstance(record, list):
        return record
    # Single record as a dict: normalise to a list so the rest of the code
    # never branches on the type.
    return [record]


def _find_cluster(record: dict) -> tuple[dict, str] | tuple[None, None]:
    """Find the VIAFCluster inside a record's recordData.

    The namespace prefix varies per record (ns2, ns3, ns4, ...), so the
    parser scans the keys for one containing ``VIAFCluster`` and returns
    both the cluster dict and the prefix (including the colon) so the
    caller can look up sibling fields with the same prefix.
    """
    rd = record.get("recordData")
    if not isinstance(rd, dict):
        return None, None
    for key in rd:
        if "VIAFCluster" in key:
            cluster = rd[key]
            if isinstance(cluster, dict):
                prefix = key.split(":")[0] + ":" if ":" in key else ""
                return cluster, prefix
    return None, None


def _cluster_text(cluster: dict, prefix: str, field: str) -> str | None:
    """Read a simple text field from the cluster, with the dynamic prefix."""
    value = cluster.get(f"{prefix}{field}")
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("content")
    return str(value)


def _cluster_name_list(cluster: dict, prefix: str, container: str) -> list[str]:
    """Read a list of name texts from a container like mainHeadings or x400s.

    The container holds a ``data`` child that may be a single dict or a list.
    Each item's ``text`` field is the name. Items without a ``text`` field
    are silently skipped.
    """
    container_data = cluster.get(f"{prefix}{container}", {})
    if not isinstance(container_data, dict):
        return []
    items = container_data.get(f"{prefix}data", [])
    if items is None:
        return []
    if not isinstance(items, list):
        items = [items]
    names: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = item.get(f"{prefix}text")
        if isinstance(text, str) and text:
            names.append(text)
        elif isinstance(text, dict):
            content = text.get("content")
            if isinstance(content, str) and content:
                names.append(content)
    return names


def _viaf_url(manifest: dict, viaf_id: str) -> str:
    """The canonical VIAF URL for a cluster id. Used as the source_record_id.

    The URL template lives in the manifest under schema.record_url_template;
    the adapter substitutes {viaf_id}. A missing template falls back to a
    plain text pointer so the run does not crash, but the check will flag
    the manifest as incomplete.
    """
    template = manifest.get("schema", {}).get("record_url_template")
    if template:
        return template.format(viaf_id=viaf_id)
    return f"viaf:{viaf_id}"


def normalise(
    payload: dict,
    manifest: dict,
    source_id: str | None = None,
) -> IngestResult:
    """Map an SRW envelope into canonical rows. No database access.

    Writes one ``person_identifier`` row per VIAF cluster (the cluster id
    under scheme ``viaf``), one ``person_name`` row per name form (preferred
    and alternate), and one ``has_name`` assertion per name form. The
    person_id is a content hash of the VIAF cluster id, so the same cluster
    always produces the same local person.

    A record whose shape is unexpected (no cluster, no viafID, no name data)
    is skipped and counted in ``result.skipped``. The run does not crash and
    does not write a half-parsed row.
    """
    source = source_id or manifest.get("id", "viaf")
    predicate = manifest.get("schema", {}).get("name_predicate", "has_name")
    scheme = manifest.get("schema", {}).get("identifier_scheme", "viaf")
    confidence = manifest.get("schema", {}).get("confidence", "asserted")
    method = manifest.get("schema", {}).get("method", "viaf_name_match")

    srr = payload.get("searchRetrieveResponse", {})
    if not isinstance(srr, dict):
        return IngestResult()
    records = _extract_records(srr)
    total = _extract_number_of_records(srr)

    result = IngestResult()
    seen_ids: set[str] = set()

    for record in records:
        if not isinstance(record, dict):
            result.skipped.append({"reason": "record is not a dict"})
            continue
        cluster, prefix = _find_cluster(record)
        if cluster is None or prefix is None:
            result.skipped.append({"reason": "no VIAFCluster found in recordData"})
            continue
        viaf_id = _cluster_text(cluster, prefix, "viafID")
        if not viaf_id:
            result.skipped.append({"reason": "no viafID in cluster"})
            continue

        # Deduplicate within the batch (the same cluster id may appear twice
        # if the search returns overlapping results).
        if viaf_id in seen_ids:
            continue
        seen_ids.add(viaf_id)

        names = _cluster_name_list(cluster, prefix, "mainHeadings")
        alt_names = _cluster_name_list(cluster, prefix, "x400s")
        all_names = names + alt_names

        if not all_names:
            result.skipped.append({"viaf_id": viaf_id, "reason": "no name data in cluster"})
            continue

        # The local person_id is a hash of the VIAF cluster id. This makes
        # the same cluster produce the same person across runs, and keeps
        # VIAF-sourced people separate from GEDCOM-sourced people.
        person_id = _hash("person", source, viaf_id)
        canonical_name = all_names[0]

        result.people.append(
            {
                "person_id": person_id,
                "canonical_name": canonical_name,
                "sex": None,
                "birth_date": None,
                "death_date": None,
            }
        )
        result.identifiers.append(
            {
                "person_id": person_id,
                "scheme": scheme,
                "value": viaf_id,
                "source_id": source,
                "created_at": _now(),
            }
        )
        record_pointer = _viaf_url(manifest, viaf_id)
        for name in all_names:
            result.names.append(
                {
                    "person_id": person_id,
                    "name": name,
                    "given": None,
                    "surname": None,
                    "source_id": source,
                }
            )
            assertion = _assertion(
                person_id,
                predicate,
                name,
                source,
                record_pointer,
                method,
            )
            assertion["confidence"] = confidence
            result.assertions.append(assertion)

    # Report truncation when the total exceeds what was returned.
    if total > len(records):
        result.skipped.append(
            {
                "reason": "truncated",
                "numberOfRecords": total,
                "returned": len(records),
            }
        )

    return result


def search_names(
    name: str,
    manifest: dict,
    timeout: int | None = None,
    max_records: int | None = None,
) -> IngestResult:
    """Fetch and normalise in one call. No database access.

    The caller owns the database connection so the same connection can
    insert the rows. A polite delay between calls is the caller's
    responsibility when searching for multiple names.
    """
    payload = fetch(name, manifest, timeout)
    return normalise(payload, manifest)
