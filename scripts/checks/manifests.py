"""Gates over source manifests, join recipes, and the search contract.

Each rule about a manifest is declared on the Pydantic models in ``genealogy.manifest``; a
gate here walks the catalog, runs the model that carries its rule, and reports the model's
error. The gate keeps the failure message and the scope (which manifests it runs over); the
model keeps the rule.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from genealogy.manifest import (
    Licence,
    MentionRule,
    SearchBlock,
    WellFormedManifest,
)

from . import ROOT, Failure, _load_manifest, _pydantic_errors


def _manifests() -> list[Path]:
    return sorted((ROOT / "sources").rglob("*.yaml"))


def check_search_blocks_declare_contract() -> None:
    """A manifest with a ``search:`` block supplies the whole engine contract.

    The contract is stated on ``SearchBlock``; ``search.py`` is generic on purpose, so a
    manifest missing one key fails at run time, mid-request, with a KeyError that names
    nothing useful. Running the model moves that failure to the commit that introduces it.
    """
    for path in _manifests():
        rel = path.relative_to(ROOT)
        data = _load_manifest(path)
        if not isinstance(data, dict) or "search" not in data:
            continue
        try:
            SearchBlock.model_validate(data["search"])
        except ValidationError as exc:
            raise Failure(f"{rel}: search: {_pydantic_errors(exc)}") from exc


def check_manifests_declare_licence() -> None:
    """Every source manifest states its licence status.

    The catalog records licence status so a source that cannot be redistributed is visible as
    such rather than quietly missing. An unstated status is the one answer that is always
    wrong. The vocabulary is the ``LicenceStatus`` type on ``Licence``.
    """
    manifests = _manifests()
    if not manifests:
        raise Failure("no source manifests found under sources/")
    for path in manifests:
        rel = path.relative_to(ROOT)
        data = _load_manifest(path)
        licence = data.get("licence") if isinstance(data, dict) else None
        try:
            Licence.model_validate(licence)
        except ValidationError as exc:
            raise Failure(f"{rel}: licence: {_pydantic_errors(exc)}") from exc


def check_recipes_propose_candidates() -> None:
    """Every join recipe names its strategy and outputs a candidate.

    A recipe that could emit a merged identity directly would break the rule that a
    machine proposes and a person decides.
    """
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
    """Every manifest declares the fields the tooling reads, and its id is unique.

    The fields are declared on ``WellFormedManifest``; only the cross-manifest id
    uniqueness is left in the loop, because no single manifest can state it.
    """
    manifests = _manifests()
    if not manifests:
        raise Failure("no source manifests found under sources/")
    seen: dict[str, Path] = {}
    for path in manifests:
        rel = path.relative_to(ROOT)
        data = _load_manifest(path)
        try:
            manifest = WellFormedManifest.model_validate(data)
        except ValidationError as exc:
            raise Failure(f"{rel}: {_pydantic_errors(exc)}") from exc
        # Case-insensitive: the CLI matches ids with ``==`` on the stored string, so
        # ``vermont-vital`` and ``Vermont-Vital`` would both be valid lookups but point at
        # different manifests - the kind of ambiguity a uniqueness check exists to prevent.
        key = manifest.id.lower()
        if key in seen:
            raise Failure(
                f"{rel}: id {manifest.id!r} collides with "
                f"{seen[key].relative_to(ROOT)}; ids address sources in the catalog and the "
                "CLI, so they must be unique (case-insensitive)"
            )
        seen[key] = path


def check_mention_predicates_render() -> None:
    """A manifest's ``mention_predicate`` must be one the report can label.

    The rule is on ``MentionRule``; the allowed set is read from the renderer's own label
    table rather than repeated here, so adding a predicate means adding it where it is
    rendered.
    """
    checked = 0
    for path in _manifests():
        rel = path.relative_to(ROOT)
        data = _load_manifest(path)
        if not isinstance(data, dict):
            continue
        try:
            manifest = MentionRule.model_validate(data)
        except ValidationError as exc:
            raise Failure(f"{rel}: {_pydantic_errors(exc)}") from exc
        if manifest.schema_block and manifest.schema_block.mention_predicate is not None:
            checked += 1
    if checked == 0:
        raise Failure(
            "no manifest declares mention_predicate; every searchable source states what its "
            "hits claim instead of inheriting a default nobody sees"
        )
