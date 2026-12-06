"""Frictionless Data Package export and import for the derived dataset.

The package is the deliverable. A downstream reader must be able to answer
"where did this row come from?" from the package alone: the assertion table
carries the source and record pointer, so provenance survives the trip. The
package is a ``datapackage.json`` plus one CSV per canonical table, with the
resource schemas declared inline so the package describes itself.

Two invariants worth naming:

* **Determinism.** Exports are byte-identical across runs. Rows are sorted by
  the table's primary key (``PRIMARY_KEYS`` in :mod:`genealogy.schema`) with an
  explicit ``ORDER BY``; storage order is not a promise. ``datapackage.json``
  carries no ``created`` timestamp, no absolute paths, and no host names, so
  two exports of the same database compare equal.
* **Schema fidelity on import.** The import path refuses anything the schema
  does not recognise: a missing resource, an unknown table, or a field the
  canonical model does not declare all fail loudly. Round-trip fidelity is
  the acceptance criterion, so the check that matters is that every table
  has the same row count after import, and that ``genealogy report <id>``
  produces byte-identical output from both databases.

The package ships recipes, not datasets. The GEDCOM and any restricted-source
data stay where their licences live; this module only exports what the
canonical tables already hold, which are derived claims with their provenance.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import duckdb

from .models import TABLES
from .schema import PRIMARY_KEYS, column_type

#: Frictionless field types, mapped from the Python types the schema uses.
#: The spec's type vocabulary is broader than what the canonical tables need;
#: this module only emits what it actually stores.
_FIELD_TYPES = {
    "TEXT": "string",
    "DOUBLE": "number",
    "BIGINT": "integer",
    "BOOLEAN": "boolean",
}


_PACKAGE_README = """\
# Origin Tree derived data package

The CSVs in this package are **derived data**: one row per canonical claim,
produced by the Origin Tree recipes from source records whose licences keep
them where they are. This package ships the recipe output, not the sources.

## Tables

Each table is one CSV. The columns and types are declared in
``datapackage.json``; the short meaning of each table:

- **person** - a person as a whole, independent of any single record's spelling.
- **person_identifier** - an external identifier (Wikidata, LOC, ...) hanging off a person.
- **person_link** - an explicit claim that two person ids are the same individual.
- **match_candidate** - a proposed equivalence awaiting a human decision (never a link).
- **person_name** - one recorded spelling of a person's name, with its validity window.
- **place** - a place that can change name and parent over time.
- **record** - a source artifact that can hold a mention (newspaper page, book, archival description, ...).
- **event** - something that happened (birth, marriage, a custom GEDCOM event, ...).
- **participation** - a person's role in an event.
- **relationship** - the working graph edge, derived from assertions.
- **assertion** - an evidence-backed claim. The unit the report cites; every row
  names the source and the record it came from.

## Provenance

Every claim traces back through ``assertion`` to its source record. A reader
who wants to verify a line in a report starts there.

## Licence

Code is Apache-2.0; the catalog and derived data in this package are CC0 1.0.
Source records keep their own licences and are not included here.
"""


def _resource_schema(model) -> dict:
    """Build the Frictionless ``schema`` block for one canonical model."""
    fields = []
    for field_name, field in model.model_fields.items():
        sql_type, _nullable = column_type(field.annotation)
        fields.append(
            {
                "name": field_name,
                "type": _FIELD_TYPES[sql_type],
            }
        )
    return {"fields": fields}


def _order_by_clause(table_name: str) -> str:
    """The ``ORDER BY`` clause that pins export order to the primary key.

    A table without a declared key falls back to every column in declaration
    order, so the sort is still deterministic - storage order is not a promise,
    and a ``LIMIT 1`` without a tie-break is the trap this module exists to
    avoid (the same trap broke determinism in ``mise run demo`` once).
    """
    key = PRIMARY_KEYS.get(table_name)
    if key:
        return ", ".join(f'"{c}"' for c in key)
    # No key: fall back to every column in model declaration order.
    for name, model in TABLES:
        if name == table_name:
            return ", ".join(f'"{f}"' for f in model.model_fields)
    return "1"


def _digests(path: Path) -> tuple[str, str, int]:
    """Return ``(md5, sha256, size)`` for one written resource file."""
    md5 = hashlib.md5()
    sha256 = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            md5.update(chunk)
            sha256.update(chunk)
    return md5.hexdigest(), sha256.hexdigest(), path.stat().st_size


def export_package(database: Path, out_dir: Path) -> dict:
    """Write a Frictionless Data Package into ``out_dir``.

    Returns the resource manifest that was written, so the caller can report
    what was exported without re-reading the file.
    """
    if not database.exists():
        raise FileNotFoundError(f"database {database} does not exist")
    out_dir.mkdir(parents=True, exist_ok=True)

    conn = duckdb.connect(str(database))
    try:
        existing_tables = {
            row[0]
            for row in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
            ).fetchall()
        }
        resources = []
        row_counts: dict[str, int] = {}
        for table_name, model in TABLES:
            if table_name not in existing_tables:
                # A missing table is not an error for export - it means the
                # database predates that table. The resource is still declared
                # in the package so a downstream reader sees the gap.
                csv_path = f"{table_name}.csv"
                (out_dir / csv_path).write_text("", encoding="utf-8")
                md5, sha256, size = _digests(out_dir / csv_path)
                resources.append(
                    {
                        "name": table_name,
                        "path": csv_path,
                        "format": "csv",
                        "mediatype": "text/csv",
                        # `hash` is the Frictionless standard field (MD5 by default).
                        # `sha256` and `bytes` are extension fields for stronger
                        # verification and size metadata.
                        "hash": md5,
                        "sha256": sha256,
                        "bytes": size,
                        "schema": _resource_schema(model),
                    }
                )
                row_counts[table_name] = 0
                continue
            csv_path = f"{table_name}.csv"
            order = _order_by_clause(table_name)
            # SQL_SCHEMA_IDENTIFIERS: table_name and order come from TABLES and PRIMARY_KEYS in the schema, not user input
            select_sql = f'SELECT * FROM "{table_name}" ORDER BY {order}'
            rows = conn.execute(select_sql).fetchall()
            columns = list(model.model_fields)
            with (out_dir / csv_path).open("w", encoding="utf-8", newline="") as fh:
                writer = csv.writer(fh, lineterminator="\n")
                writer.writerow(columns)
                for row in rows:
                    writer.writerow(["" if v is None else v for v in row])
            md5, sha256, size = _digests(out_dir / csv_path)
            resources.append(
                {
                    "name": table_name,
                    "path": csv_path,
                    "format": "csv",
                    "mediatype": "text/csv",
                    # `hash` is the Frictionless standard field (MD5 by default).
                    # `sha256` and `bytes` are extension fields for stronger
                    # verification and size metadata.
                    "hash": md5,
                    "sha256": sha256,
                    "bytes": size,
                    "schema": _resource_schema(model),
                }
            )
            row_counts[table_name] = len(rows)
    finally:
        conn.close()

    # Content-addressed version: a digest over the payload files only. Hashing
    # datapackage.json itself would be circular, and a timestamp would break
    # the determinism invariant. Two exports of the same database share this.
    payload = "".join(f"{r['name']}:{r['sha256']}\n" for r in resources)
    version = "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()

    datapackage = {
        "name": "origin-tree-derived",
        "title": "Origin Tree derived data",
        "description": (
            "Derived genealogical claims with provenance. Recipes, not datasets: "
            "source records stay where their licences live."
        ),
        "profile": "tabular-data-package",
        "version": version,
        "resources": resources,
    }
    (out_dir / "datapackage.json").write_text(
        json.dumps(datapackage, indent=2, ensure_ascii=False, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    (out_dir / "README.md").write_text(_PACKAGE_README, encoding="utf-8")
    return {"resources": resources, "row_counts": row_counts, "version": version}


class PackageError(Exception):
    """The package is malformed in a way the schema can detect.

    Raised rather than returning a partial result: a package that loads half
    its tables silently would look like success, and the whole point of the
    round-trip check is to fail loudly.
    """


def import_package(package_dir: Path, database: Path) -> dict:
    """Load a Frictionless Data Package into a fresh DuckDB.

    Applies the canonical DDL, then loads each declared resource. Refuses a
    package that names an unknown table, carries an unknown field, or is
    missing a table the schema declares - round-trip fidelity is the
    acceptance criterion, and a partial load is not fidelity.
    """
    from .schema import ddl

    dp_path = package_dir / "datapackage.json"
    if not dp_path.exists():
        raise PackageError(f"no datapackage.json in {package_dir}")
    datapackage = json.loads(dp_path.read_text(encoding="utf-8"))
    resources = datapackage.get("resources") or []
    if not resources:
        raise PackageError("datapackage.json declares no resources")

    declared = {r["name"]: r for r in resources}
    canonical = dict(TABLES)

    unknown = sorted(set(declared) - set(canonical))
    if unknown:
        raise PackageError(
            f"package names table(s) the schema does not define: {', '.join(unknown)}"
        )
    missing = sorted(set(canonical) - set(declared))
    if missing:
        raise PackageError(f"package is missing table(s) the schema defines: {', '.join(missing)}")

    # Field-level check before any data lands, so a mismatched column fails
    # before a single row is inserted rather than partway through.
    for name, resource in declared.items():
        model = canonical[name]
        expected = set(model.model_fields)
        actual = {f["name"] for f in resource.get("schema", {}).get("fields", [])}
        extra = sorted(actual - expected)
        if extra:
            raise PackageError(
                f"resource {name!r} carries field(s) the schema does not have: {', '.join(extra)}"
            )
        dropped = sorted(expected - actual)
        if dropped:
            raise PackageError(
                f"resource {name!r} is missing field(s) the schema defines: {', '.join(dropped)}"
            )

    if database.exists():
        # A fresh database is the contract: an existing file would mix old rows
        # with the import and the row-count comparison would lie.
        raise PackageError(f"database {database} already exists; import expects a fresh path")

    conn = duckdb.connect(str(database))
    row_counts: dict[str, int] = {}
    try:
        conn.execute(ddl())
        for name, model in TABLES:
            resource = declared[name]
            csv_path = package_dir / resource["path"]
            if not csv_path.exists():
                raise PackageError(f"resource {name!r} is missing its CSV at {csv_path}")
            fields = list(model.model_fields)
            with csv_path.open("r", encoding="utf-8", newline="") as fh:
                reader = csv.reader(fh)
                header = next(reader, None)
                if header is None:
                    # Empty file: zero rows, which is fine for an empty table.
                    row_counts[name] = 0
                    continue
                if header != fields:
                    raise PackageError(
                        f"resource {name!r} CSV header {header} does not match "
                        f"the schema fields {fields}"
                    )
                placeholders = ", ".join(["?"] * len(fields))
                cols = ", ".join(f'"{f}"' for f in fields)
                # SQL_SCHEMA_IDENTIFIERS: name and cols come from the canonical schema (TABLES and model fields), not user input
                insert_sql = f'INSERT INTO "{name}" ({cols}) VALUES ({placeholders})'
                count = 0
                for raw in reader:
                    if len(raw) != len(fields):
                        raise PackageError(
                            f"resource {name!r} row has {len(raw)} value(s), expected {len(fields)}"
                        )
                    # csv.reader returns strings; cast empty strings to None for
                    # nullable columns so the round-trip matches the original.
                    coerced = []
                    for value, field_name in zip(raw, fields, strict=True):
                        if value == "":
                            field = model.model_fields[field_name]
                            # A non-nullable text field with an empty-string
                            # default keeps the empty string; a nullable field
                            # becomes NULL so the round-trip matches.
                            if field.default is None and _is_nullable(field.annotation):
                                coerced.append(None)
                            else:
                                coerced.append(value)
                        else:
                            coerced.append(_coerce(value, field_name, model))
                    conn.execute(insert_sql, coerced)
                    count += 1
                row_counts[name] = count
    except PackageError:
        conn.close()
        # Leave the partial database in place so the operator can inspect it;
        # the error message names the problem.
        raise
    finally:
        # ``conn`` may already be closed in the error path; ``close()`` is
        # idempotent on a DuckDB connection, so a second call is harmless.
        conn.close()
    return {"row_counts": row_counts}


def _is_nullable(annotation: object) -> bool:
    """True when the annotation is ``X | None``."""
    import types
    import typing

    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        return type(None) in typing.get_args(annotation)
    return False


def _coerce(value: str, field_name: str, model) -> object:
    """Cast a CSV string back to the field's Python type.

    CSV has no type system, so the round-trip depends on this matching the
    schema: a ``float`` field that lands as a string would sort differently
    and the byte-identical report check would fail for the wrong reason.
    """
    import types
    import typing

    field = model.model_fields[field_name]
    annotation = field.annotation
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        inner = next(a for a in typing.get_args(annotation) if a is not type(None))
    else:
        inner = annotation
    if inner is float:
        return float(value)
    if inner is int:
        return int(value)
    if inner is bool:
        return value.lower() in {"true", "1", "yes"}
    return value
