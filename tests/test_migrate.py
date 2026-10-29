"""Migration tests: an old database is upgraded in place, or refused without damage.

Each test builds a database shaped like the pre-rename schema, so the assertions describe a
real upgrade rather than a synthetic one. The refusal cases matter more than the success
case: a migration that refuses and leaves the file untouched is recoverable, and a migration
that half-applies is not.
"""

from __future__ import annotations

import duckdb
import pytest

from genealogy import migrate as migrate_module
from genealogy.migrate import MigrationError, migrate


def _legacy_database(tmp_path) -> str:
    """A database as the code wrote it before the page -> record rename."""
    path = str(tmp_path / "legacy.duckdb")
    conn = duckdb.connect(path)
    conn.execute(
        'CREATE TABLE "page" (page_id TEXT NOT NULL, page_url TEXT, '
        "publication_date TEXT, resource_id TEXT, title TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO page VALUES ('p1', 'http://x', '1820-03-20', 'r1', 'Alexandria gazette')"
    )
    conn.execute("INSERT INTO page VALUES ('p2', 'http://y', '1820-03-20', 'r2', 'Another page')")
    conn.execute('CREATE TABLE "person" (person_id TEXT NOT NULL, canonical_name TEXT NOT NULL)')
    conn.execute("INSERT INTO person VALUES ('pe1', 'William Pitt Waugh')")
    conn.close()
    return path


def _tables(path: str) -> set[str]:
    conn = duckdb.connect(path, read_only=True)
    try:
        rows = conn.execute("SELECT table_name FROM information_schema.tables").fetchall()
        return {row[0] for row in rows}
    finally:
        conn.close()


def _rows(path: str, sql: str) -> list[tuple]:
    conn = duckdb.connect(path, read_only=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _has_primary_key(path: str, table: str) -> bool:
    conn = duckdb.connect(path, read_only=True)
    try:
        rows = conn.execute(
            "SELECT constraint_type FROM duckdb_constraints() WHERE table_name = ?", [table]
        ).fetchall()
        return any(row[0] == "PRIMARY KEY" for row in rows)
    finally:
        conn.close()


def test_migration_refuses_rather_than_inventing_a_provenance_value(tmp_path):
    """A NOT NULL column the old table lacks needs a decision, not a default."""
    path = _legacy_database(tmp_path)
    with pytest.raises(MigrationError, match=r"--set record\.source_id"):
        migrate(path)


def test_refused_migration_leaves_the_database_untouched(tmp_path):
    """The whole migration runs in one transaction, so a refusal rolls the rename back."""
    path = _legacy_database(tmp_path)
    with pytest.raises(MigrationError):
        migrate(path)
    tables = _tables(path)
    assert "page" in tables
    assert "record" not in tables
    assert _rows(path, "SELECT count(*) FROM page")[0][0] == 2


def test_supplied_values_complete_the_migration(tmp_path):
    path = _legacy_database(tmp_path)
    steps = migrate(
        path, {"record.source_id": "legacy-unknown", "record.record_kind": "newspaper_page"}
    )
    assert any("renamed table page -> record" in step for step in steps)
    assert any("renamed column record.page_id -> record_id" in step for step in steps)
    rows = _rows(
        path,
        "SELECT record_id, record_key, record_kind, source_id, title FROM record ORDER BY 1",
    )
    assert rows == [
        ("p1", "r1", "newspaper_page", "legacy-unknown", "Alexandria gazette"),
        ("p2", "r2", "newspaper_page", "legacy-unknown", "Another page"),
    ]


def test_migration_declares_the_primary_key_on_the_migrated_table(tmp_path):
    """DuckDB cannot ALTER ADD a key, so the table is rebuilt to carry one."""
    path = _legacy_database(tmp_path)
    migrate(path, {"record.source_id": "legacy-unknown", "record.record_kind": "newspaper_page"})
    assert _has_primary_key(path, "record")
    assert _has_primary_key(path, "person")


def test_migration_preserves_rows_in_tables_it_does_not_rebuild(tmp_path):
    path = _legacy_database(tmp_path)
    migrate(path, {"record.source_id": "legacy-unknown", "record.record_kind": "newspaper_page"})
    assert _rows(path, "SELECT person_id, canonical_name FROM person") == [
        ("pe1", "William Pitt Waugh")
    ]


def test_second_migration_is_a_no_op(tmp_path):
    path = _legacy_database(tmp_path)
    migrate(path, {"record.source_id": "legacy-unknown", "record.record_kind": "newspaper_page"})
    assert migrate(path) == []


def test_freshly_initialised_database_needs_no_migration(tmp_path):
    from genealogy.cli import init

    path = tmp_path / "fresh.duckdb"
    init(path)
    assert migrate(str(path)) == []


def test_migration_reports_colliding_keys_instead_of_dropping_rows(tmp_path):
    """Duplicates that violate the new key stop the copy; nothing is silently discarded."""
    path = str(tmp_path / "dup.duckdb")
    conn = duckdb.connect(path)
    conn.execute(
        'CREATE TABLE "record" (record_id TEXT NOT NULL, source_id TEXT NOT NULL, '
        "record_kind TEXT NOT NULL, record_url TEXT NOT NULL, title TEXT NOT NULL, "
        "record_key TEXT NOT NULL)"
    )
    conn.execute("INSERT INTO record VALUES ('dup', 's1', 'book', 'http://a', 'A', 'k1')")
    conn.execute("INSERT INTO record VALUES ('dup', 's1', 'book', 'http://b', 'B', 'k2')")
    conn.close()
    with pytest.raises(MigrationError, match="collide on the primary key"):
        migrate(path)
    assert _rows(path, "SELECT count(*) FROM record")[0][0] == 2


def test_column_renames_match_the_canonical_model():
    """A rename table entry that names a column the model lacks would fail at migration time."""
    from genealogy.models import TABLES

    fields = {name: set(model.model_fields) for name, model in TABLES}
    for table, renames in migrate_module.COLUMN_RENAMES.items():
        for old, new in renames.items():
            assert new in fields[table], f"{table}.{new} is not a canonical column"
            assert old not in fields[table], f"{table}.{old} is still a canonical column"
