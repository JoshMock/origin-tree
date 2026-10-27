"""SQL DDL for DuckDB, generated from the canonical Pydantic models.

The models in :mod:`genealogy.models` are the authored source of truth; this
module only translates them. A test asserts every model field appears in its
table's DDL, so adding a field without regenerating fails the test run instead of
drifting silently.

Nullability follows the annotation: ``str`` becomes ``NOT NULL``, ``str | None``
becomes nullable.

Primary keys are declared here rather than in the models, because they are a
storage decision and not a property of a claim. Every key is a tuple of columns
already ``NOT NULL``, so declaring one changes no data. ``PRIMARY_KEYS`` is the
one place to look; a table absent from it gets no key and stays as it was.

Why they exist at all: without a key a plain ``INSERT`` has nothing to conflict
with, so re-running an adapter silently duplicated its rows (39 page rows over 21
distinct ids, measured). With a key the same re-run is a no-op, which is what the
join recipes already promise. This is decision 12 in the plan, closed by Josh.

Two gaps worth knowing:

- **Existing databases do not gain keys.** ``CREATE TABLE IF NOT EXISTS`` means a
  database created before this change keeps its keyless schema, and ``ON CONFLICT
  DO NOTHING`` in ``ingest.py`` has nothing to conflict with. Rebuilding the
  database from scratch is the migration path; there is no ALTER TABLE here
  because the schema is still young enough that a rebuild is cheaper than a
  migration script.
- **Time-windowed rows collapse on the key.** ``person_name`` and ``relationship``
  carry ``valid_from`` / ``valid_to`` but the key does not include them, so two
  records of the same name (or relationship) from the same source in different
  windows would collide. Current adapters do not populate the windows, so this is
  not yet a real loss; if one starts, the key needs revisiting.
"""

from __future__ import annotations

import types
import typing

from .models import TABLES, BaseModel

_SQL_TYPES = {
    str: "TEXT",
    float: "DOUBLE",
    int: "BIGINT",
    bool: "BOOLEAN",
}

#: Primary key columns per table. Absent means "no key declared".
#: Composite keys are used where one id alone is not unique for that row's meaning
#: (a name recorded by two sources is two claims, not one).
PRIMARY_KEYS: dict[str, tuple[str, ...]] = {
    "person": ("person_id",),
    "person_identifier": ("person_id", "scheme", "value", "source_id"),
    "person_link": ("link_id",),
    "match_candidate": ("candidate_id",),
    "person_name": ("person_id", "name", "source_id"),
    "place": ("place_id",),
    "page": ("page_id",),
    "event": ("event_id",),
    "participation": ("event_id", "person_id", "role"),
    "relationship": ("subject_id", "predicate", "object_id", "source_id"),
    "assertion": ("assertion_id",),
}


def _unwrap_optional(annotation: object) -> tuple[object, bool]:
    """Return (inner type, is_nullable) for ``X`` or ``X | None``."""
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0], True
    return annotation, False


def column_type(annotation: object) -> tuple[str, bool]:
    """Map a Pydantic field annotation to (SQL type, nullable)."""
    inner, nullable = _unwrap_optional(annotation)
    sql_type = _SQL_TYPES.get(inner)
    if sql_type is None:
        raise TypeError(f"unsupported field type for DDL generation: {inner!r}")
    return sql_type, nullable


def table_ddl(name: str, model: type[BaseModel]) -> str:
    """One ``CREATE TABLE`` statement for a canonical table."""
    columns = []
    for field_name, field in model.model_fields.items():
        sql_type, nullable = column_type(field.annotation)
        null_clause = "" if nullable else " NOT NULL"
        columns.append(f'    "{field_name}" {sql_type}{null_clause}')
    key = PRIMARY_KEYS.get(name)
    if key:
        # A key naming a column the model does not have would produce DDL DuckDB
        # rejects at runtime; fail here instead, where the message names the table.
        missing = [column for column in key if column not in model.model_fields]
        if missing:
            raise KeyError(f"primary key for {name} names unknown column(s): {missing}")
        key_clause = "    PRIMARY KEY (" + ", ".join(f'"{c}"' for c in key) + ")"
        columns.append(key_clause)
    body = ",\n".join(columns)
    return f'CREATE TABLE IF NOT EXISTS "{name}" (\n{body}\n);'


def ddl() -> str:
    """All canonical tables in dependency-free order."""
    return "\n\n".join(table_ddl(name, model) for name, model in TABLES) + "\n"
