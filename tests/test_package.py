"""Round-trip tests for the Frictionless Data Package export/import.

The acceptance criterion is one sentence: *export survives round-trip through
DuckDB.* The tests below pin every part of that claim - row counts, byte-
identical report output, determinism across two exports, and rejection of
malformed packages - so a regression in any one of them fails loudly.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import duckdb
import pytest

from genealogy.ingest import ingest_file, insert
from genealogy.models import TABLES
from genealogy.package import (
    PackageError,
    export_package,
    import_package,
)
from genealogy.report import render_markdown
from genealogy.schema import ddl

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "sample.ged"
SOURCE = "package-test"


@pytest.fixture()
def database(tmp_path):
    path = tmp_path / "src.duckdb"
    conn = duckdb.connect(str(path))
    conn.execute(ddl())
    insert(conn, ingest_file(FIXTURE, SOURCE), SOURCE)
    conn.close()
    return path


def _row_counts(path: Path) -> dict[str, int]:
    conn = duckdb.connect(str(path))
    try:
        return {
            name: conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name, _ in TABLES
        }
    finally:
        conn.close()


def _first_person_id(path: Path) -> str:
    conn = duckdb.connect(str(path))
    try:
        row = conn.execute(
            "SELECT subject_id FROM assertion "
            "GROUP BY subject_id ORDER BY count(*) DESC, subject_id LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    return row[0]


def test_export_declares_every_canonical_table(database, tmp_path):
    """The package is derived from the schema, not a literal list."""
    out = tmp_path / "pkg"
    result = export_package(database, out)
    declared = {r["name"] for r in result["resources"]}
    canonical = {name for name, _ in TABLES}
    assert declared == canonical, (
        f"package declares {sorted(declared)}, schema defines {sorted(canonical)}"
    )
    assert (out / "datapackage.json").exists()
    assert (out / "README.md").exists()
    for resource in result["resources"]:
        assert resource["format"] == "csv"
        assert "schema" in resource
        assert (out / resource["path"]).exists()


def test_round_trip_row_counts(database, tmp_path):
    """Every table has the same row count after export and import."""
    src_counts = _row_counts(database)
    out = tmp_path / "pkg"
    export_package(database, out)
    dst = tmp_path / "rt.duckdb"
    import_package(out, dst)
    dst_counts = _row_counts(dst)
    assert src_counts == dst_counts


def test_round_trip_report_is_byte_identical(database, tmp_path):
    """The acceptance criterion: the report renders the same bytes from both."""
    person_id = _first_person_id(database)
    out = tmp_path / "pkg"
    export_package(database, out)
    dst = tmp_path / "rt.duckdb"
    import_package(out, dst)

    src_conn = duckdb.connect(str(database))
    dst_conn = duckdb.connect(str(dst))
    try:
        src_md = render_markdown(src_conn, person_id)
        dst_md = render_markdown(dst_conn, person_id)
    finally:
        src_conn.close()
        dst_conn.close()
    assert src_md == dst_md, "report output differs after round-trip"


def test_two_exports_are_byte_identical(database, tmp_path):
    """Determinism: the same database produces the same bytes twice."""
    a = tmp_path / "a"
    b = tmp_path / "b"
    export_package(database, a)
    export_package(database, b)

    a_files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(a.iterdir())}
    b_files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(b.iterdir())}
    assert a_files == b_files, "two exports of the same database differ"


def test_datapackage_json_has_no_clock_or_host(database, tmp_path):
    """No timestamps, absolute paths, or host names - otherwise the determinism
    check fails for the wrong reason."""
    out = tmp_path / "pkg"
    export_package(database, out)
    dp = json.loads((out / "datapackage.json").read_text(encoding="utf-8"))
    # Top-level keys only: the assertion table has a ``created_at`` field, so
    # substring matching would trip over legitimate schema content.
    for forbidden in ("created", "contributors"):
        assert forbidden not in dp, (
            f"datapackage.json has top-level key {forbidden!r}; the package must "
            "not carry anything that changes between runs"
        )
    text = json.dumps(dp)
    for forbidden in ("/home", "/tmp", "localhost"):
        assert forbidden not in text, (
            f"datapackage.json contains {forbidden!r}; the package must not "
            "carry anything that changes between runs"
        )


def test_missing_resource_is_rejected(database, tmp_path):
    """A package that drops a table the schema defines fails loudly."""
    out = tmp_path / "pkg"
    export_package(database, out)
    (out / "assertion.csv").unlink()
    dp = json.loads((out / "datapackage.json").read_text(encoding="utf-8"))
    dp["resources"] = [r for r in dp["resources"] if r["name"] != "assertion"]
    (out / "datapackage.json").write_text(json.dumps(dp), encoding="utf-8")

    dst = tmp_path / "rt.duckdb"
    with pytest.raises(PackageError, match="missing table"):
        import_package(out, dst)


def test_unknown_table_is_rejected(tmp_path):
    """A package that names a table the schema does not define fails loudly."""
    out = tmp_path / "pkg"
    out.mkdir()
    dp = {
        "name": "bogus",
        "profile": "tabular-data-package",
        "resources": [
            {
                "name": "not_a_real_table",
                "path": "not_a_real_table.csv",
                "format": "csv",
                "schema": {"fields": [{"name": "x", "type": "string"}]},
            }
        ],
    }
    (out / "datapackage.json").write_text(json.dumps(dp), encoding="utf-8")
    (out / "not_a_real_table.csv").write_text("x\n1\n", encoding="utf-8")

    dst = tmp_path / "rt.duckdb"
    with pytest.raises(PackageError, match="does not define"):
        import_package(out, dst)


def test_unknown_field_is_rejected(database, tmp_path):
    """A package that adds a field the schema does not have fails loudly."""
    out = tmp_path / "pkg"
    export_package(database, out)
    dp = json.loads((out / "datapackage.json").read_text(encoding="utf-8"))
    for resource in dp["resources"]:
        if resource["name"] == "person":
            resource["schema"]["fields"].append({"name": "invented_field", "type": "string"})
            break
    (out / "datapackage.json").write_text(json.dumps(dp), encoding="utf-8")

    dst = tmp_path / "rt.duckdb"
    with pytest.raises(PackageError, match="does not have"):
        import_package(out, dst)


def test_import_refuses_existing_database(database, tmp_path):
    """Import expects a fresh path; overwriting an existing file would lie about
    the row counts."""
    out = tmp_path / "pkg"
    export_package(database, out)
    with pytest.raises(PackageError, match="already exists"):
        import_package(out, database)


def test_empty_package_directory_is_rejected(tmp_path):
    """A directory with no datapackage.json is not a package."""
    empty = tmp_path / "empty"
    empty.mkdir()
    dst = tmp_path / "rt.duckdb"
    with pytest.raises(PackageError, match=r"no datapackage\.json"):
        import_package(empty, dst)


def test_import_is_idempotent_via_re_export(database, tmp_path):
    """Export -> import -> export -> import: the second import matches the first.

    Catches the class of bug where import silently changes a value (e.g. an
    empty string vs NULL) that only shows up on the second trip.
    """
    out1 = tmp_path / "pkg1"
    export_package(database, out1)
    dst1 = tmp_path / "rt1.duckdb"
    import_package(out1, dst1)

    out2 = tmp_path / "pkg2"
    export_package(dst1, out2)
    dst2 = tmp_path / "rt2.duckdb"
    import_package(out2, dst2)

    assert _row_counts(dst1) == _row_counts(dst2)
    # And the CSV bytes match too - a second trip through the package should
    # not change anything.
    for name in sorted((out1).iterdir()):
        if name.name == "datapackage.json":
            continue
        assert name.read_bytes() == (out2 / name.name).read_bytes()


def test_resources_carry_matching_checksums(database, tmp_path):
    """Every declared checksum is the checksum of the file it names."""
    out = tmp_path / "pkg"
    result = export_package(database, out)
    for resource in result["resources"]:
        payload = (out / resource["path"]).read_bytes()
        assert resource["hash"] == hashlib.md5(payload).hexdigest()
        assert resource["sha256"] == hashlib.sha256(payload).hexdigest()
        assert resource["bytes"] == len(payload)
    datapackage = json.loads((out / "datapackage.json").read_text(encoding="utf-8"))
    assert datapackage["version"].startswith("sha256:")


def test_version_changes_when_data_changes(database, tmp_path):
    """The content-addressed version follows the payload in both directions."""
    first = tmp_path / "first"
    version_a = export_package(database, first)["version"]

    conn = duckdb.connect(str(database))
    conn.execute("DELETE FROM event WHERE rowid = (SELECT min(rowid) FROM event)")
    conn.close()

    second = tmp_path / "second"
    version_b = export_package(database, second)["version"]

    assert version_a != version_b
