"""The DDL and the Pydantic models must not drift apart."""

from __future__ import annotations

import duckdb

from genealogy.models import TABLES
from genealogy.schema import ddl, table_ddl


def test_ddl_has_every_table():
    sql = ddl()
    for name, _ in TABLES:
        assert f'CREATE TABLE IF NOT EXISTS "{name}"' in sql


def test_every_model_field_becomes_a_column():
    """Adding a field to a model without regenerating DDL fails here."""
    for name, model in TABLES:
        statement = table_ddl(name, model)
        for field_name in model.model_fields:
            assert f'"{field_name}"' in statement, f"{name}.{field_name} missing from DDL"


def test_ddl_applies_to_duckdb():
    conn = duckdb.connect(":memory:")
    try:
        conn.execute(ddl())
        count = conn.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'main'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == len(TABLES)


def test_ddl_is_idempotent():
    conn = duckdb.connect(":memory:")
    try:
        conn.execute(ddl())
        conn.execute(ddl())
        count = conn.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'main'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == len(TABLES)


def test_every_key_column_exists_on_its_model():
    """A key naming a column the model lacks would fail at CREATE TABLE time."""
    from genealogy.schema import PRIMARY_KEYS

    for name, key in PRIMARY_KEYS.items():
        model = dict(TABLES)[name]
        for column in key:
            assert column in model.model_fields, f"{name} key names unknown column {column}"


def test_ddl_declares_primary_keys():
    """Without a key, a plain INSERT has nothing to conflict with and re-running
    an adapter silently duplicates its rows."""
    from genealogy.schema import PRIMARY_KEYS

    for name, key in PRIMARY_KEYS.items():
        statement = table_ddl(name, dict(TABLES)[name])
        expected = "PRIMARY KEY (" + ", ".join(f'"{c}"' for c in key) + ")"
        assert expected in statement, f"{name} DDL is missing {expected}"


def test_reinserting_the_same_rows_is_a_no_op():
    """The whole point of the keys: a second ingest of identical data changes nothing."""
    from genealogy.ingest import IngestResult, insert
    from genealogy.models import Person

    conn = duckdb.connect(":memory:")
    try:
        conn.execute(ddl())
        row = Person(person_id="p1", canonical_name="William Pitt Waugh", sex="M")
        result = IngestResult(people=[row.model_dump()])
        insert(conn, result, "test")
        insert(conn, result, "test")
        count = conn.execute("SELECT count(*) FROM person").fetchone()[0]
    finally:
        conn.close()
    assert count == 1


def test_name_windows_are_part_of_the_key():
    """The same name in two different windows is two claims, not one.

    The key used to be (person_id, name, source_id), which silently collapsed a
    person's name recorded for different periods into a single row. The window is
    now in the key; an exact duplicate still collapses, which is what keeps a
    re-run a no-op.
    """
    from genealogy.ingest import IngestResult, insert

    conn = duckdb.connect(":memory:")
    try:
        conn.execute(ddl())
        base = {"person_id": "p1", "name": "William Pitt Waugh", "source_id": "test"}
        rows = [
            {**base, "valid_from": "1800", "valid_to": "1810"},
            {**base, "valid_from": "1810", "valid_to": "1820"},
            {**base, "valid_from": "1800", "valid_to": "1810"},
        ]
        insert(conn, IngestResult(names=rows), "test")
        count = conn.execute("SELECT count(*) FROM person_name").fetchone()[0]
    finally:
        conn.close()
    assert count == 2


def test_key_columns_cannot_be_null():
    """A key column that accepts NULL cannot be part of a primary key in DuckDB."""
    from genealogy.schema import PRIMARY_KEYS

    for name, key in PRIMARY_KEYS.items():
        statement = table_ddl(name, dict(TABLES)[name])
        for column in key:
            assert f'"{column}" TEXT NOT NULL' in statement, (
                f"{name}.{column} is in the primary key but is nullable"
            )


def test_optional_fields_are_nullable():
    from genealogy.models import Person

    statement = table_ddl("person", Person)
    # canonical_name is required; death_date is optional
    assert '"canonical_name" TEXT NOT NULL' in statement
    assert '"death_date" TEXT,' in statement or '"death_date" TEXT\n' in statement
