"""The ``genealogy`` command line.

Phase 1 walking skeleton: create the local database and apply the canonical
schema, emit the DDL, probe the DuckDB build, and stub the server the plan
promises. ``serve`` arrives with the query layer in task 1.5.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb

from . import __version__, schema


def _connect(path: Path) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(path))


def init(database: Path) -> int:
    """Create the database and apply the canonical schema."""
    conn = _connect(database)
    try:
        conn.execute(schema.ddl())
        count = conn.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'main'"
        ).fetchone()[0]
        version = conn.execute("SELECT version()").fetchone()[0]
    finally:
        conn.close()
    print(f"initialised {database} (DuckDB {version}, {count} canonical tables)")
    return 0


def emit_schema() -> int:
    """Print the canonical schema. Pipe it into anything that speaks SQL."""
    print(schema.ddl(), end="")
    return 0


def probe() -> int:
    """Print the DuckDB version this build links against."""
    conn = duckdb.connect(":memory:")
    try:
        version = conn.execute("SELECT version()").fetchone()[0]
    finally:
        conn.close()
    print(f"genealogy {__version__} links DuckDB {version}")
    return 0


def ingest(gedcom: Path, source_id: str, database: Path) -> int:
    """Load a GEDCOM into the canonical tables, one assertion per fact."""
    if not gedcom.exists():
        print(f"error: {gedcom} does not exist", file=sys.stderr)
        return 1
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    from .ingest import ingest_file, insert

    result = ingest_file(gedcom, source_id)
    conn = _connect(database)
    try:
        insert(conn, result, source_id)
    finally:
        conn.close()
    counts = ", ".join(f"{n} {table}" for table, n in result.counts.items() if n)
    print(f"ingested {gedcom.name} as {source_id}: {counts}")
    return 0


def serve(database: Path) -> int:
    """Answer questions from the local database. Stub until task 1.5."""
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    print("serve arrives with the query layer in task 1.5")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="genealogy",
        description="Origin Tree — a genealogy data layer that keeps provenance on every assertion",
    )
    parser.add_argument("--version", action="version", version=f"genealogy {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="create the local database and load the canonical schema")
    p_init.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    sub.add_parser("schema", help="print the canonical schema as SQL DDL")
    sub.add_parser("probe", help="print the DuckDB version this build links against")

    p_ingest = sub.add_parser("ingest", help="load a GEDCOM into the canonical tables")
    p_ingest.add_argument("--gedcom", type=Path, required=True)
    p_ingest.add_argument("--source-id", required=True, help="catalog id for the file, e.g. waugh-ged")
    p_ingest.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_serve = sub.add_parser("serve", help="answer questions from the local database")
    p_serve.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    args = parser.parse_args(argv)

    if args.command == "init":
        return init(args.database)
    if args.command == "schema":
        return emit_schema()
    if args.command == "probe":
        return probe()
    if args.command == "ingest":
        return ingest(args.gedcom, args.source_id, args.database)
    if args.command == "serve":
        return serve(args.database)
    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
