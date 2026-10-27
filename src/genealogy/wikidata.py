"""Wikidata adapter: read the source manifest, fetch entities, emit canonical rows.

Driven by ``sources/wikidata.yaml``. The manifest carries the endpoint, the query
parameters and the property-to-predicate map, so nothing here hardcodes a URL or a
field name. That is the "recipe owns where the data lives" half of the catalog
architecture; the code only knows how to execute a manifest of this shape.

Access path: ``wbgetentities`` per QID. A probe on 2026-10-26 measured a simple
SPARQL query at 202-707 ms, but adding the ``prov:wasDerivedFrom`` join to pull
reference records pushed it past 40 s. ``wbgetentities`` returned Q42 (315 claims)
with its references intact in 582 ms. So the adapter fetches per entity and keeps
each claim's reference URL as the assertion's ``source_record_id`` — the citation
trail points at the authority Wikidata cites (VIAF, Wikipedia, an archive), not at
Wikidata itself. That distinction is the whole reason to use an external source:
the claim is Wikidata's, the evidence is the referenced authority's.

v0 scope, deliberately narrow:

* Literal claims (dates) become person columns and assertions.
* Place claims create a ``place`` row keyed on the QID and assert against its id.
* Person and organization claims keep the raw QID as the object for now. Deciding
  what Q350 *is* means resolving it against our own people, which is task 2.2 and
  whose thresholds are a product decision. Recording the QID honestly beats
  guessing a label and losing the join key.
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


def _request_params(manifest: dict) -> dict:
    params = dict(manifest.get("acquisition", {}).get("params") or {})
    params.setdefault("format", "json")
    return params


def fetch(
    qids: list[str],
    manifest: dict,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """Fetch raw entity payloads for the given QIDs in one request."""
    if not qids:
        return {"entities": {}}
    params = _request_params(manifest)
    params["ids"] = "|".join(qids)
    url = _api_url(manifest) + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    entities = payload.get("entities", {})
    if not entities:
        raise ValueError(f"no entities returned for {qids}")
    return payload


def _time_text(value: dict) -> str | None:
    """Wikidata time value -> the original-ish date text, precision respected."""
    raw = value.get("time")
    if not isinstance(raw, str):
        return None
    sign = "-" if raw.startswith("-") else ""
    date_part = raw.lstrip("+-").split("T")[0]
    parts = date_part.split("-")
    if len(parts) != 3:
        return raw
    year, month, day = parts
    precision = value.get("precision", 11)
    if precision >= 11 and day != "00":
        return f"{sign}{year}-{month}-{day}"
    if precision >= 10 and month != "00":
        return f"{sign}{year}-{month}"
    return f"{sign}{year}"


def _datavalue(statement: dict):
    return statement.get("mainsnak", {}).get("datavalue", {}).get("value")


def _reference_pointer(statement: dict) -> str | None:
    """The authority Wikidata cites: a reference URL, else the stated-in QID."""
    for reference in statement.get("references", []):
        snaks = reference.get("snaks", {})
        for snak in snaks.get("P854", []):  # reference URL
            value = snak.get("datavalue", {}).get("value")
            if isinstance(value, str) and value:
                return value
        for snak in snaks.get("P248", []):  # stated in
            value = snak.get("datavalue", {}).get("value")
            if isinstance(value, dict) and value.get("id"):
                return value["id"]
    return None


def _statements(entity: dict, prop: str) -> list[dict]:
    """Non-deprecated statements for one property."""
    return [s for s in entity.get("claims", {}).get(prop, []) if s.get("rank") != "deprecated"]


def _referenced_qids(entity: dict, claims: dict) -> set[str]:
    """QIDs referenced by entity-valued claims, so labels can be fetched in one batch."""
    found: set[str] = set()
    for prop in claims:
        for statement in _statements(entity, prop):
            value = _datavalue(statement)
            if isinstance(value, dict) and value.get("id"):
                found.add(value["id"])
    return found


def _labels_for(qids: set[str], manifest: dict, timeout: int) -> dict[str, str]:
    """One extra request for referenced entities' labels. Best effort."""
    if not qids:
        return {}
    params = _request_params(manifest)
    params["ids"] = "|".join(sorted(qids)[:50])
    params["props"] = "labels"
    url = _api_url(manifest) + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:  # labels are a display nicety; never fail the import over them
        return {}
    labels = {}
    for qid, entity in payload.get("entities", {}).items():
        label = entity.get("labels", {}).get("en", {}).get("value")
        if label:
            labels[qid] = label
    return labels


def _label(entity: dict) -> str:
    for lang in ("en", "en-gb", "en-us"):
        value = entity.get("labels", {}).get(lang, {}).get("value")
        if value:
            return value
    for value in entity.get("labels", {}).values():
        if value.get("value"):
            return value["value"]
    return entity.get("id", "(unlabelled)")


def _aliases(entity: dict) -> list[str]:
    return [a.get("value") for a in entity.get("aliases", {}).get("en", []) if a.get("value")]


def _is_human(entity: dict) -> bool:
    """True when the entity's P31 (instance of) includes Q5 (human).

    The adapter imports entities as person rows, so a county or city that
    lacks P31=Q5 must not become a person named "Wilkes County". An entity
    with no P31 claim at all is also not confirmed human and is skipped.
    """
    p31_statements = _statements(entity, "P31")
    for statement in p31_statements:
        value = _datavalue(statement)
        if isinstance(value, dict) and value.get("id") == "Q5":
            return True
    return False


def normalise(
    payload: dict,
    manifest: dict,
    source_id: str | None = None,
    labels: dict[str, str] | None = None,
) -> IngestResult:
    """Map a wbgetentities payload into canonical rows. No database access.

    Entities whose P31 (instance of) does not include Q5 (human) are skipped
    and recorded in ``result.skipped`` with the reason. The adapter imports
    entities as person rows, so a county or city must not become a person
    named "Wilkes County". Place support is not implemented; that is a known
    gap, not something this change builds.
    """
    source = source_id or manifest.get("id", "wikidata")
    claims_map: dict = manifest.get("schema", {}).get("claims", {})
    sex_property = manifest.get("schema", {}).get("sex_property")
    sex_values: dict = manifest.get("schema", {}).get("sex_values", {})
    labels = labels or {}
    result = IngestResult()

    for qid, entity in payload.get("entities", {}).items():
        if not isinstance(entity, dict) or "claims" not in entity:
            continue
        if not _is_human(entity):
            p31_statements = _statements(entity, "P31")
            if not p31_statements:
                reason = "no P31 claim; not confirmed human"
            else:
                reason = "P31 does not include Q5 (human); place support is not implemented"
            result.skipped.append({"qid": qid, "reason": reason})
            continue
        person_id = _hash("person", source, qid)
        label = _label(entity)
        birth_date = death_date = None
        sex = None

        # Dates first: they fill person columns, so the row is complete before assertions land.
        for prop, spec in claims_map.items():
            if spec.get("type") != "date":
                continue
            for statement in _statements(entity, prop):
                text = _time_text(_datavalue(statement) or {})
                if text is None:
                    continue
                column = spec.get("column")
                if column == "birth_date":
                    birth_date = birth_date or text
                elif column == "death_date":
                    death_date = death_date or text
                result.assertions.append(
                    _assertion(
                        person_id,
                        spec["predicate"],
                        text,
                        source,
                        _reference_pointer(statement),
                        "wikidata_import",
                    )
                )

        if sex_property:
            for statement in _statements(entity, sex_property):
                value = _datavalue(statement)
                qid_value = value.get("id") if isinstance(value, dict) else None
                if qid_value in sex_values:
                    sex = sex_values[qid_value]
                    result.assertions.append(
                        _assertion(
                            person_id,
                            "has_sex",
                            sex,
                            source,
                            _reference_pointer(statement),
                            "wikidata_import",
                        )
                    )
                break

        result.people.append(
            {
                "person_id": person_id,
                "canonical_name": label,
                "sex": sex,
                "birth_date": birth_date,
                "death_date": death_date,
            }
        )
        scheme = manifest.get("schema", {}).get("identifier_scheme")
        if scheme:
            result.identifiers.append(
                {
                    "person_id": person_id,
                    "scheme": scheme,
                    "value": qid,
                    "source_id": source,
                    "created_at": _now(),
                }
            )
        result.names.append(
            {
                "person_id": person_id,
                "name": label,
                "given": None,
                "surname": None,
                "source_id": source,
            }
        )
        result.assertions.append(
            _assertion(person_id, "has_name", label, source, qid, "wikidata_import")
        )
        for alias in _aliases(entity):
            result.names.append(
                {
                    "person_id": person_id,
                    "name": alias,
                    "given": None,
                    "surname": None,
                    "source_id": source,
                }
            )
            result.assertions.append(
                _assertion(person_id, "has_name", alias, source, qid, "wikidata_import")
            )

        for prop, spec in claims_map.items():
            if spec.get("type") == "date":
                continue
            for statement in _statements(entity, prop):
                value = _datavalue(statement)
                pointer = _reference_pointer(statement)
                if isinstance(value, dict) and value.get("id"):
                    target = value["id"]
                    if spec.get("place"):
                        place_id = _hash("place", target)
                        result.places.append(
                            {
                                "place_id": place_id,
                                "name": labels.get(target, target),
                                "latitude": None,
                                "longitude": None,
                                "parent_place_id": None,
                                "valid_from": None,
                                "valid_to": None,
                            }
                        )
                        target = place_id
                    result.assertions.append(
                        _assertion(
                            person_id,
                            spec["predicate"],
                            target,
                            source,
                            pointer,
                            "wikidata_import",
                        )
                    )
                elif isinstance(value, str):
                    result.assertions.append(
                        _assertion(
                            person_id,
                            spec["predicate"],
                            value,
                            source,
                            pointer,
                            "wikidata_import",
                        )
                    )
    return result


def ingest_qids(
    qids: list[str],
    manifest_path: str | Path,
    timeout: int = DEFAULT_TIMEOUT,
) -> IngestResult:
    """Fetch and normalise in one call. The CLI connects and inserts the rows."""
    manifest = load_manifest(manifest_path)
    payload = fetch(qids, manifest, timeout)
    labels = _labels_for(
        set().union(
            *(
                _referenced_qids(e, manifest.get("schema", {}).get("claims", {}))
                for e in payload.get("entities", {}).values()
                if isinstance(e, dict)
            )
        ),
        manifest,
        timeout,
    )
    return normalise(payload, manifest, labels=labels)
