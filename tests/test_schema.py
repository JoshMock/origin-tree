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


def test_optional_fields_are_nullable():
    from genealogy.models import Person

    statement = table_ddl("person", Person)
    # canonical_name is required; death_date is optional
    assert '"canonical_name" TEXT NOT NULL' in statement
    assert '"death_date" TEXT,' in statement or '"death_date" TEXT\n' in statement
