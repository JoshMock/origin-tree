"""Gates over source manifests, join recipes, and the search contract."""

from __future__ import annotations

import re
from pathlib import Path

from genealogy.manifest import problems, urls_of

from . import LICENCE_STATUSES, ROOT, Failure

#: The keys ``src/genealogy/search.py`` reads out of a manifest's ``search:`` block. A
#: missing key is a KeyError after the network request, which is the expensive place to
#: find out; the contract is cheap to state and cheap to check at commit time.
SEARCH_CONTRACT_KEYS = ("url", "params", "results_path", "record_kind", "fields")

#: Placeholders the engine substitutes. Anything else survives into the request and the
#: API answers a well-formed envelope with zero results, which reads as "no mentions" -
#: the silent-empty failure the engine raises on at run time. Catching it here means the
#: commit that introduces it fails instead of the first live search.
SEARCH_PLACEHOLDERS = ("{name}", "{row_cap}", "{year_start}", "{year_end}")


def check_search_blocks_declare_contract() -> None:
    """A manifest with a ``search:`` block supplies the whole engine contract.

    ``search.py`` is generic on purpose: adding a source is a data change. The price is
    that a manifest missing one key fails at run time, mid-request, with a KeyError that
    names nothing useful. This states the contract up front and names the missing field.
    """
    import yaml

    for path in sorted((ROOT / "sources").rglob("*.yaml")):
        rel = path.relative_to(ROOT)
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict) or "search" not in data:
            continue
        block = data["search"]
        if not isinstance(block, dict):
            raise Failure(f"{rel}: search is a {type(block).__name__}; it is a mapping")
        # A form-driven source (FreeBMD posts a multipart form and parses HTML) declares
        # ``form_url`` instead of ``url`` and has its own adapter; the generic JSON engine
        # never reads it. Everything else with a ``search:`` block is the engine's.
        if "form_url" in block:
            continue
        for key in SEARCH_CONTRACT_KEYS:
            if key not in block:
                raise Failure(
                    f"{rel}: search.{key} is missing. The generic engine reads "
                    f"{', '.join(SEARCH_CONTRACT_KEYS)}; a manifest without them fails "
                    "at run time with a KeyError instead of here"
                )
        fields = block["fields"]
        if not isinstance(fields, dict):
            raise Failure(f"{rel}: search.fields is a {type(fields).__name__}; it is a mapping")
        for key in ("record_key", "title"):
            if not str(fields.get(key) or "").strip():
                raise Failure(
                    f"{rel}: search.fields.{key} is missing; every record needs the source's "
                    "own identifier and a title to cite it by"
                )
        # A citation needs a link. Either the source hands one back per result (``fields.url``)
        # or the manifest builds one from a field (``search.url_template``).
        if (
            not str(fields.get("url") or "").strip()
            and not str(block.get("url_template") or "").strip()
        ):
            raise Failure(
                f"{rel}: search declares neither fields.url nor search.url_template. A mention "
                "the reader cannot click is not a citation; declare one"
            )
        params = block["params"]
        if not isinstance(params, dict) or not params:
            raise Failure(f"{rel}: search.params is empty; the request needs at least the name")
        for name, value in params.items():
            text = value if isinstance(value, str) else " ".join(str(v) for v in value or [])
            for placeholder in re.findall(r"\{[a-z_]+\}", text):
                if placeholder not in SEARCH_PLACEHOLDERS:
                    raise Failure(
                        f"{rel}: search.params.{name} uses {placeholder}, which the engine does "
                        f"not substitute. Allowed: {', '.join(SEARCH_PLACEHOLDERS)}. An unfilled "
                        "placeholder is sent literally and the API answers zero results"
                    )
        # response_format is optional (defaults to json) but if declared must be one the
        # engine reads; a typo survives into the request and raises at run time.
        response_format = block.get("response_format")
        if response_format is not None and str(response_format).strip().lower() not in (
            "json",
            "sru",
        ):
            raise Failure(
                f"{rel}: search.response_format is {response_format!r}; the engine reads "
                "'json' or 'sru'. A value the engine does not recognise raises at run time"
            )


def check_manifests_declare_licence() -> None:
    """Every source manifest states its licence status.

    The catalog records licence status so a source that cannot be redistributed is
    visible as such rather than quietly missing. An unstated status is the one answer
    that is always wrong.
    """
    import yaml

    # Recursive on purpose: sources/ is grouped into subdirectories as the catalog
    # grows (newspapers/, censuses/, ...), and a flat glob would silently skip every
    # manifest that moved into one. A skipped manifest is an unchecked licence.
    manifests = sorted((ROOT / "sources").rglob("*.yaml"))
    if not manifests:
        raise Failure("no source manifests found under sources/")
    for path in manifests:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        status = (data.get("licence") or {}).get("status")
        if status not in LICENCE_STATUSES:
            raise Failure(
                f"{path.relative_to(ROOT)}: licence.status is {status!r}; "
                f"declare one of {sorted(LICENCE_STATUSES)} under licence:.status"
            )


def check_recipes_propose_candidates() -> None:
    """Every join recipe names its strategy and outputs a candidate.

    A recipe that could emit a merged identity directly would break the rule that a
    machine proposes and a person decides.
    """
    import yaml

    recipes = sorted((ROOT / "joins").rglob("*.yaml"))
    if not recipes:
        raise Failure("no join recipes found under joins/")
    for path in recipes:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        rel = path.relative_to(ROOT)
        if not data.get("strategy"):
            raise Failure(f"{rel}: declares no strategy - say how it matches")
        if data.get("output") != "candidate":
            raise Failure(
                f"{rel}: output is {data.get('output')!r}; a recipe must declare "
                "output: candidate. Only a human decision may create a link."
            )


def check_manifests_well_formed() -> None:
    """Every manifest declares the fields the tooling reads, and only once.

    ``check_manifests_declare_licence`` asks one question of each file; this asks the
    rest. A manifest missing ``acquisition.urls`` is invisible to the nightly probe, so a
    dead source would keep a healthy badge: that is the silent failure the probe exists to
    prevent, arriving through the manifest instead of the network.

    ``urls: []`` is allowed, because some records really are only readable in a reading
    room. It requires ``acquisition.note`` explaining why, so an empty list is a stated
    fact rather than an omission.
    """
    import yaml

    manifests = sorted((ROOT / "sources").rglob("*.yaml"))
    if not manifests:
        raise Failure("no source manifests found under sources/")
    seen: dict[str, Path] = {}
    for path in manifests:
        rel = path.relative_to(ROOT)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise Failure(f"{rel}: not valid YAML - {exc}") from exc
        if not isinstance(data, dict):
            raise Failure(f"{rel}: top level is a {type(data).__name__}; a manifest is a mapping")
        for field in ("id", "title", "kind", "provider"):
            value = data.get(field)
            if not isinstance(value, str) or not value.strip():
                raise Failure(
                    f"{rel}: {field} is missing or empty; every manifest declares {field}"
                )
        source_id = data["id"]
        # Case-insensitive: the CLI matches ids with ``==`` on the stored string, so
        # ``vermont-vital`` and ``Vermont-Vital`` would both be valid lookups but point at
        # different manifests - the kind of ambiguity a uniqueness check exists to prevent.
        key = source_id.lower()
        if key in seen:
            raise Failure(
                f"{rel}: id {source_id!r} collides with "
                f"{seen[key].relative_to(ROOT)}; ids address sources in the catalog and the "
                "CLI, so they must be unique (case-insensitive)"
            )
        seen[key] = path

        acquisition = data.get("acquisition")
        if not isinstance(acquisition, dict):
            raise Failure(f"{rel}: acquisition is missing; it declares method and urls")
        if not acquisition.get("method"):
            raise Failure(
                f"{rel}: acquisition.method is missing; name how the data is reached "
                "(api, bulk_download, scrape, manual)"
            )
        raw_urls = acquisition.get("urls")
        if raw_urls is None:
            raise Failure(
                f"{rel}: acquisition.urls is missing. Declare the URLs the probe should check, "
                "or urls: [] plus an acquisition.note saying why nothing is checkable"
            )
        if not isinstance(raw_urls, list):
            raise Failure(f"{rel}: acquisition.urls is a {type(raw_urls).__name__}; it is a list")
        if not raw_urls and not str(acquisition.get("note") or "").strip():
            raise Failure(
                f"{rel}: acquisition.urls is empty and nothing says why. Add acquisition.note "
                "explaining that the records are not reachable at a URL, or the empty list reads "
                "as an unfinished entry"
            )
        # The shape rules live in genealogy.manifest so the probe, the adapters and this
        # check cannot disagree about what a URL entry is. Each entry is a mapping carrying
        # url and a type from the closed set, because a bare string leaves every reader to
        # guess whether a URL answers a program or a person.
        for problem in problems(data):
            raise Failure(f"{rel}: {problem}")
        for entry in urls_of(data):
            # A parameterised URL answers 400 to the probe's bare request, so a working
            # source wears a dead badge. Templates belong in the adapter's call or a comment.
            if any(marker in entry["url"] for marker in ("{", "}", "<", ">")):
                raise Failure(
                    f"{rel}: {entry['url']!r} is a URL template. The probe sends a bare request "
                    "and a parameterised URL answers 400, so the source would be reported dead. "
                    "Declare the bare endpoint and keep the template in a comment or the adapter"
                )

        licence = data.get("licence")
        if not isinstance(licence, dict):
            raise Failure(f"{rel}: licence is missing; it declares status and terms")


def check_mention_predicates_render() -> None:
    """A manifest's ``mention_predicate`` must be one the report can label.

    A predicate the renderer has no label for still prints, so the failure is
    quiet: a source's hits would appear in the report under their raw predicate
    instead of in the section that tells the reader what they are. Worse, a typo
    in ``name_lead`` would put unreviewed name matches back among the citations,
    which is the one thing this gate exists to prevent.

    The allowed set is read from the renderer's own label table rather than
    repeated here, so adding a predicate means adding it where it is rendered.
    """
    import yaml

    from genealogy.query import _LABELS

    manifests = sorted((ROOT / "sources").rglob("*.yaml"))
    checked = 0
    for path in manifests:
        rel = path.relative_to(ROOT)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise Failure(f"{rel}: not valid YAML - {exc}") from exc
        if not isinstance(data, dict):
            continue
        schema = data.get("schema") or {}
        if not isinstance(schema, dict):
            continue
        declared = schema.get("mention_predicate")
        if declared is None:
            continue
        checked += 1
        if declared not in _LABELS:
            allowed = ", ".join(sorted(_LABELS))
            raise Failure(
                f"{rel}: mention_predicate {declared!r} has no label in genealogy.query._LABELS, "
                f"so the report cannot say what the claim is. Known predicates: {allowed}"
            )
        search = data.get("search") or {}
        serves_generic_engine = isinstance(search, dict) and bool(search.get("endpoint"))
        if declared == "mentioned_in" and serves_generic_engine:
            raise Failure(
                f"{rel}: this manifest is served by the generic search engine (it declares "
                "search.endpoint) and also declares 'mentioned_in'. The engine matches a name in "
                "the source's index without reading the record, so its hits are name leads - "
                "declare 'name_lead', or give the source a purpose-built adapter that reads the "
                "record the way FreeBMD and Chronicling America do"
            )
    if checked == 0:
        raise Failure(
            "no manifest declares mention_predicate; every searchable source states what its "
            "hits claim instead of inheriting a default nobody sees"
        )
