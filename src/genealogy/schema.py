"""SQL DDL for DuckDB, generated from the canonical Pydantic models.

The models in :mod:`genealogy.models` are the authored source of truth; this
module only translates them. A test asserts every model field appears in its
table's DDL, so adding a field without regenerating fails the test run instead of
drifting silently.

Nullability follows the annotation: ``str`` becomes ``NOT NULL``, ``str | None``
becomes nullable. No primary keys or indexes are invented at v0 — those are
schema decisions, not mechanical ones.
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
    body = ",\n".join(columns)
    return f'CREATE TABLE IF NOT EXISTS "{name}" (\n{body}\n);'


def ddl() -> str:
    """All canonical tables in dependency-free order."""
    return "\n\n".join(table_ddl(name, model) for name, model in TABLES) + "\n"
