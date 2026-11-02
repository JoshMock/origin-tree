"""Registry index tests.

The acceptance criterion is one sentence: *a hub directory can be turned into a
file that names each published dataset at an exact version.* The tests below pin
that claim - the version reaches the index, a package that cannot be pinned is
refused rather than listed, undeclared fields are omitted rather than invented,
and re-indexing an unchanged directory produces the same bytes.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from genealogy.ingest import ingest_file, insert
from genealogy.package import export_package
from genealogy.registry import (
    INDEX_PROFILE,
    RegistryError,
    build_index,
    index_entry,
    write_index,
)
from genealogy.schema import ddl

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "sample.ged"
SOURCE = "registry-test"


def _package(directory: Path, **overrides) -> Path:
    """Write a minimal but valid package manifest into ``directory``."""
    manifest = {
        "name": "origin-tree-derived",
        "title": "Origin Tree derived data",
        "version": "sha256:" + "0" * 64,
        "resources": [{"name": "person", "path": "person.csv"}],
    }
    manifest.update(overrides)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "datapackage.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


@pytest.fixture()
def database(tmp_path):
    path = tmp_path / "src.duckdb"
    conn = duckdb.connect(str(path))
    conn.execute(ddl())
    insert(conn, ingest_file(FIXTURE, SOURCE), SOURCE)
    conn.close()
    return path


def test_index_entry_names_the_package_at_its_version(tmp_path):
    entry = index_entry(_package(tmp_path / "pkg"))

    assert entry["name"] == "origin-tree-derived"
    assert entry["version"] == "sha256:" + "0" * 64
    assert entry["path"] == "pkg"
    assert entry["resources"] == 1


def test_package_without_a_version_is_refused(tmp_path):
    package = _package(tmp_path / "pkg")
    manifest = json.loads((package / "datapackage.json").read_text(encoding="utf-8"))
    del manifest["version"]
    (package / "datapackage.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(RegistryError, match="no version"):
        index_entry(package)


def test_directory_without_a_manifest_is_refused(tmp_path):
    with pytest.raises(RegistryError, match="no datapackage"):
        index_entry(tmp_path / "empty")


def test_index_skips_containers_and_orders_by_name(tmp_path):
    _package(tmp_path / "b_second", name="b-package")
    _package(tmp_path / "a_first", name="a-package")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "todo.md").write_text("scratch", encoding="utf-8")

    index = build_index(tmp_path)

    assert index["profile"] == INDEX_PROFILE
    assert index["count"] == 2
    assert [entry["name"] for entry in index["packages"]] == ["a-package", "b-package"]


def test_undeclared_licence_and_lineage_are_omitted(tmp_path):
    plain = index_entry(_package(tmp_path / "plain"))
    assert "licenses" not in plain
    assert "derived_from" not in plain

    declared = index_entry(
        _package(
            tmp_path / "declared",
            licenses=[{"name": "CC0-1.0"}],
            derived_from=["waugh-core@sha256:abc"],
        )
    )
    assert declared["licenses"] == ["CC0-1.0"]
    assert declared["derived_from"] == ["waugh-core@sha256:abc"]


def test_real_export_is_indexed_at_the_version_it_declares(database, tmp_path):
    hub = tmp_path / "hub"
    result = export_package(database, hub / "demo")

    index = write_index(hub, hub / "index.json")
    written = json.loads((hub / "index.json").read_text(encoding="utf-8"))

    assert index["count"] == 1
    assert index["packages"][0]["version"] == result["version"]
    assert index["packages"][0]["resources"] == len(result["resources"])
    assert written == index


def test_reindexing_an_unchanged_directory_is_byte_identical(tmp_path):
    _package(tmp_path / "pkg")

    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    write_index(tmp_path, first)
    write_index(tmp_path, second)

    assert first.read_bytes() == second.read_bytes()


def test_manifest_that_is_not_valid_json_is_refused(tmp_path):
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "datapackage.json").write_text("{not valid", encoding="utf-8")

    with pytest.raises(RegistryError, match="not valid JSON"):
        index_entry(package)


def test_manifest_that_is_a_json_array_is_refused(tmp_path):
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "datapackage.json").write_text("[1, 2, 3]", encoding="utf-8")

    with pytest.raises(RegistryError, match="not a JSON object"):
        index_entry(package)


def test_version_that_is_not_a_string_is_refused(tmp_path):
    with pytest.raises(RegistryError, match="no version"):
        index_entry(_package(tmp_path / "pkg", version=42))


def test_resources_that_is_not_a_list_is_refused(tmp_path):
    with pytest.raises(RegistryError, match="resources is not a list"):
        index_entry(_package(tmp_path / "pkg", resources="oops"))


def test_licenses_that_is_not_a_list_is_refused(tmp_path):
    with pytest.raises(RegistryError, match="licenses is not a list"):
        index_entry(_package(tmp_path / "pkg", licenses="CC0-1.0"))


def test_derived_from_that_is_not_a_list_is_refused(tmp_path):
    with pytest.raises(RegistryError, match="derived_from is not a list"):
        index_entry(_package(tmp_path / "pkg", derived_from="ref"))
