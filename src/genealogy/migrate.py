"""Upgrade an existing database to the current canonical schema, in place.

The README used to say "rebuild is the migration path", which was true while the demo
database was the only database that existed. It stops being true the moment anyone keeps a
database: rebuilding throws away every assertion they have accumulated. This module closes
that gap.

What a migration does, in order, and what it deliberately does not do:

1. **Rename the table.** ``page`` became ``record`` when the honest rename landed. A table
   rename loses nothing, so it is always safe.
2. **Rename the columns.** ``page_id`` / ``page_url`` / ``publication_date`` /
   ``resource_id`` became ``record_id`` / ``record_url`` / ``record_date`` /
   ``record_key``. Also lossless.
3. **Add missing columns.** A column the model declares but the table lacks is added with
   the model's type. A non-nullable text column whose model default is ``""`` gets
   ``DEFAULT ''``, which is the schema's established "unknown" value. A non-nullable column
   with no default cannot be added to a table that holds rows without inventing a value,
   and the schema's one non-negotiable is that a provenance column is never invented - so
   the migration refuses and asks for the value through ``--set``. That is a decision, not
   a default.
4. **Add a missing primary key.** DuckDB cannot add a key to an existing table, so the table
   is rebuilt: create it under a temporary name from the canonical DDL, copy the rows, drop
   the old table, rename. Rows that would collide on the key stop the copy - a key violation
   means the old database holds duplicates, and silently dropping them would destroy
   assertions. The message names the table and the columns.

It does **not** rewrite identifiers. The referenced-place hash changed when places started
carrying coordinates (decision 15 in the plan), so a database written before that change
holds place ids the current code no longer computes. Migrating cannot fix that, because the
old id and the new id both describe a real row; the duplicate appears on the next adapter
run. Rebuild the database when that matters, and keep this limitation stated here rather
than discovered in a report.
"""

from __future__ import annotations

import duckdb

from . import schema
from .models import TABLES

#: Tables renamed since the first schema. Old name -> canonical name.
TABLE_RENAMES: dict[str, str] = {"page": "record"}

#: Columns renamed inside a table. Canonical table name -> {old: new}.
COLUMN_RENAMES: dict[str, dict[str, str]] = {
    "record": {
        "page_id": "record_id",
        "page_url": "record_url",
        "publication_date": "record_date",
        "resource_id": "record_key",
    }
}


class MigrationError(RuntimeError):
    """A migration cannot proceed without a human decision. Nothing is committed."""


def _table_names(conn: duckdb.DuckDBPyConnection) -> set[str]:
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
    ).fetchall()
    return {row[0] for row in rows}


def _columns(conn: duckdb.DuckDBPyConnection, table: str) -> list[str]:
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'main' AND table_name = ? ORDER BY ordinal_position",
        [table],
    ).fetchall()
    return [row[0] for row in rows]


def _has_primary_key(conn: duckdb.DuckDBPyConnection, table: str) -> bool:
    rows = conn.execute(
        "SELECT constraint_type FROM duckdb_constraints() WHERE table_name = ?", [table]
    ).fetchall()
    return any(row[0] == "PRIMARY KEY" for row in rows)


def _row_count(conn: duckdb.DuckDBPyConnection, table: str) -> int:
    # SQL_SCHEMA_IDENTIFIERS: table names come from the canonical models, not user input
    return conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]


def migrate(database: str | None, values: dict[str, str] | None = None) -> list[str]:
    """Bring ``database`` up to the canonical schema. Returns the steps applied.

    ``values`` supplies the values a migration cannot invent, keyed ``table.column``. An
    empty list means the database was already current. Every step is reported rather than
    summarised, because "what did this do to my data" is the only question a migration has
    to answer well.
    """
    values = dict(values or {})
    conn = duckdb.connect(str(database))
    steps: list[str] = []
    # One transaction over the whole migration: DuckDB's DDL is transactional, so a refusal
    # half-way leaves the file exactly as it was. A migration that leaves a renamed table and
    # a half-added column behind is worse than one that did nothing.
    conn.execute("BEGIN TRANSACTION")
    try:
        present = _table_names(conn)
        for old, new in TABLE_RENAMES.items():
            if old in present and new not in present:
                conn.execute(f'ALTER TABLE "{old}" RENAME TO "{new}"')
                steps.append(f"renamed table {old} -> {new}")
                present = _table_names(conn)

        for name, model in TABLES:
            if name not in present:
                conn.execute(schema.table_ddl(name, model))
                steps.append(f"created table {name}")
                continue

            for old, new in COLUMN_RENAMES.get(name, {}).items():
                columns = _columns(conn, name)
                if old in columns and new not in columns:
                    conn.execute(f'ALTER TABLE "{name}" RENAME COLUMN "{old}" TO "{new}"')
                    steps.append(f"renamed column {name}.{old} -> {new}")

            existing = _columns(conn, name)
            backfills: dict[str, str] = {}
            for field_name, field in model.model_fields.items():
                if field_name in existing:
                    continue
                sql_type, nullable = schema.column_type(field.annotation)
                clause = " NOT NULL" if not nullable else ""
                default = " DEFAULT ''" if not nullable and field.default == "" else ""
                if not nullable and not default and _row_count(conn, name):
                    supplied = values.get(f"{name}.{field_name}")
                    if supplied is None:
                        raise MigrationError(
                            f"{name}.{field_name} is declared NOT NULL with no default and the "
                            f"table already holds rows. Supply a value with "
                            f"--set {name}.{field_name}=<value>; guessing one would put a "
                            "provenance value in the database that nothing supports"
                        )
                    backfills[field_name] = supplied
                    continue
                try:
                    # SQL_SCHEMA_IDENTIFIERS: table and column names come from the canonical models, not user input
                    conn.execute(
                        f'ALTER TABLE "{name}" ADD COLUMN "{field_name}" {sql_type}{clause}{default}'
                    )
                except duckdb.ConstraintException as exc:
                    raise MigrationError(
                        f"{name}.{field_name} cannot be added to a non-empty table without a "
                        f"default. Supply a value with --set {name}.{field_name}=<value> "
                        f"(DuckDB said: {exc})"
                    ) from exc
                steps.append(f"added column {name}.{field_name}")

            key = schema.PRIMARY_KEYS.get(name)
            if backfills or (key and not _has_primary_key(conn, name)):
                _rebuild_table(conn, name, model, key or (), backfills, steps)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return steps


def _rebuild_table(
    conn: duckdb.DuckDBPyConnection,
    name: str,
    model: type,
    key: tuple[str, ...],
    backfills: dict[str, str],
    steps: list[str],
) -> None:
    """Recreate a table from the canonical DDL and copy its rows into the new one.

    Used for both jobs that need a key or a NOT NULL column the table lacks: DuckDB can
    ALTER ADD neither without a default. Copying rather than patching keeps the DDL and the
    file in agreement, which is the whole point of the canonical schema.
    """
    staging = f"__{name}_migrating"
    conn.execute(f'DROP TABLE IF EXISTS "{staging}"')
    conn.execute(schema.table_ddl(name, model, physical_name=staging))
    columns = _columns(conn, name)
    for column in key:
        if column not in columns:
            raise MigrationError(
                f"{name} cannot be rebuilt with its primary key ({', '.join(key)}): the table "
                f"has no column {column}. Map or add it first"
            )
    targets: list[str] = []
    sources: list[str] = []
    params: list[str] = []
    for field_name in model.model_fields:
        targets.append(f'"{field_name}"')
        if field_name in columns:
            sources.append(f'"{field_name}"')
        elif field_name in backfills:
            # A supplied value is a literal in the SELECT list, not a column reference: the
            # old table has no such column to read from.
            sources.append("?")
            params.append(backfills[field_name])
        else:
            raise MigrationError(
                f"{name}.{field_name} has no source value to copy; supply one with --set"
            )
    # SQL_SCHEMA_IDENTIFIERS: table and column names come from the canonical models and the table's own schema
    select = (
        f'INSERT INTO "{staging}" ({", ".join(targets)}) SELECT {", ".join(sources)} FROM "{name}"'
    )
    try:
        conn.execute(select, params)
    except duckdb.ConstraintException as exc:
        # A failed statement aborts the transaction, so nothing is cleaned up here: the
        # outer ROLLBACK removes the staging table along with every other step.
        reason = (
            f"rows collide on the primary key ({', '.join(key)})"
            if key
            else "a NOT NULL column got no value"
        )
        raise MigrationError(
            f"{name} cannot be copied into the canonical table: {reason}, so a silent copy would "
            "lose or fabricate rows. Dedupe deliberately, then migrate again "
            f"(DuckDB said: {exc})"
        ) from exc
    conn.execute(f'DROP TABLE "{name}"')
    conn.execute(f'ALTER TABLE "{staging}" RENAME TO "{name}"')
    if backfills:
        steps.append(
            f"rebuilt {name} with {len(backfills)} supplied value(s): "
            + ", ".join(sorted(backfills))
        )
    if key:
        steps.append(f"declared primary key on {name} ({', '.join(key)})")
