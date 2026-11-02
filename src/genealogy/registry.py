"""Build a registry index over exported Data Packages.

A static index, not a service. The hub's first layer is a file that names which
derived datasets exist and at which content-addressed version, so a consumer can
fetch an exact artifact instead of whatever a mutable path holds today. Nothing
listens on a port and nothing is hosted, which keeps the whole loop runnable on a
laptop; a catalog node later serves the same format.

An entry only repeats what the package itself declares. A package that names no
version cannot be pinned, so it is refused rather than listed behind a null that
would read as "version unknown" when the truth is "not addressable". Licence and
lineage are carried through when a package declares them and omitted when it does
not - the index records, it does not invent.

The index is deterministic: packages are ordered by name and version, and no
timestamp is written, so re-indexing an unchanged directory produces the same
bytes and a diff means something changed.
"""

from __future__ import annotations

import json
from pathlib import Path

#: Written into the index so a consumer knows what it is reading before parsing
#: the packages. Bump only when the shape changes incompatibly.
INDEX_PROFILE = "origin-tree-registry-index"


class RegistryError(Exception):
    """Raised when a package cannot be indexed."""


def index_entry(package_dir: Path) -> dict:
    """Return one index entry for one exported package directory."""
    manifest_path = package_dir / "datapackage.json"
    if not manifest_path.exists():
        raise RegistryError(f"{package_dir} holds no datapackage.json")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RegistryError(f"{manifest_path} is not valid JSON: {exc}") from exc
    if not isinstance(manifest, dict):
        raise RegistryError(f"{manifest_path} is not a JSON object")

    version = manifest.get("version")
    if not isinstance(version, str) or not version:
        raise RegistryError(
            f"{manifest_path} declares no version, so the package cannot be pinned to a "
            "content-addressed artifact. Re-export it with a current genealogy."
        )

    resources = manifest.get("resources") or []
    if not isinstance(resources, list):
        raise RegistryError(f"{manifest_path}: resources is not a list")

    entry = {
        "name": manifest.get("name") or package_dir.name,
        "title": manifest.get("title") or "",
        "version": version,
        "path": package_dir.name,
        "resources": len(resources),
    }

    licences = manifest.get("licenses")
    if licences:
        if not isinstance(licences, list):
            raise RegistryError(f"{manifest_path}: licenses is not a list")
        entry["licenses"] = [
            licence.get("name", "") if isinstance(licence, dict) else str(licence)
            for licence in licences
        ]
    derived_from = manifest.get("derived_from")
    if derived_from:
        if not isinstance(derived_from, list):
            raise RegistryError(f"{manifest_path}: derived_from is not a list")
        entry["derived_from"] = list(derived_from)
    return entry


def build_index(root: Path) -> dict:
    """Index ``root``: the package in it, or every package directory under it.

    A directory that holds a ``datapackage.json`` is indexed as one package; a
    directory that does not is treated as a container and each child that holds
    one is indexed. Children without a manifest are skipped - a hub directory
    collects working files beside its packages, and skipping is not the same as
    accepting, because a package that exists but cannot be pinned still raises.
    """
    if not root.is_dir():
        raise RegistryError(f"{root} is not a directory")

    if (root / "datapackage.json").exists():
        entries = [index_entry(root)]
    else:
        entries = [
            index_entry(child)
            for child in sorted(root.iterdir())
            if child.is_dir() and (child / "datapackage.json").exists()
        ]

    entries.sort(key=lambda entry: (entry["name"], entry["version"]))
    return {
        "profile": INDEX_PROFILE,
        "count": len(entries),
        "packages": entries,
    }


def write_index(root: Path, out_path: Path) -> dict:
    """Build the index for ``root`` and write it to ``out_path``."""
    index = build_index(root)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return index
