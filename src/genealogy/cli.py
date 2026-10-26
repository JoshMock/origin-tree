"""The ``genealogy`` command line.

Phase 1 walking skeleton: create the local database and apply the canonical schema, emit the DDL,
probe the DuckDB build, ingest a GEDCOM, and answer "why do you believe this?" for a person.
"""

from __future__ import annotations

import argparse
import os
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


def _open_query(database: Path):
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return None
    return _connect(database)


def person(person_id: str, database: Path) -> int:
    """Print every assertion about one person, each traced to its source record."""
    from .query import person_report

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        report = person_report(conn, person_id)
    finally:
        conn.close()
    if report is None:
        print(f"error: no person with id {person_id}", file=sys.stderr)
        print("run `genealogy persons` to list ids", file=sys.stderr)
        return 1
    print(report)
    return 0


def persons(database: Path) -> int:
    """List every person, so the opaque ids are discoverable."""
    from .query import _sex_label, list_people

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        rows = list_people(conn)
    finally:
        conn.close()
    if not rows:
        print("no people in this database; run `genealogy ingest` first")
        return 0
    for pid, name, sex, birth, _death in rows:
        details = " ".join(x for x in [_sex_label(sex) or "", birth or ""] if x)
        suffix = f"  ({details})" if details else ""
        print(f"{pid}  {name}{suffix}")
    return 0


def link(person_a: str, person_b: str, source_id: str, database: Path,
         method: str, confidence: str, source_record_id: str | None) -> int:
    """Record that two person ids are the same individual."""
    from .links import add_link

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        link_id = add_link(conn, person_a, person_b, source_id, method, confidence, source_record_id)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(f"linked {person_a} and {person_b} as the same individual ({link_id})")
    return 0


def wikidata(qids: list[str], manifest: Path, database: Path, timeout: int) -> int:
    """Fetch Wikidata entities and load their claims as assertions."""
    from .ingest import insert
    from .wikidata import ingest_qids

    if not manifest.exists():
        print(f"error: manifest {manifest} does not exist", file=sys.stderr)
        return 1
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    try:
        result = ingest_qids(qids, manifest, timeout)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    conn = _connect(database)
    try:
        insert(conn, result, "wikidata")
    except Exception as exc:
        print(f"error: inserting rows failed: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    counts = ", ".join(f"{n} {table}" for table, n in result.counts.items() if n)
    print(f"ingested {len(qids)} Wikidata entities: {counts}")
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

    p_person = sub.add_parser("person", help="print every assertion about one person")
    p_person.add_argument("person_id")
    p_person.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_persons = sub.add_parser("persons", help="list every person in the database")
    p_persons.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_link = sub.add_parser("link", help="record that two person ids are the same individual")
    p_link.add_argument("person_a")
    p_link.add_argument("person_b")
    p_link.add_argument("--source-id", required=True, help="who asserts the link, e.g. curator:josh")
    p_link.add_argument("--method", default="manual_curated", help="how the equivalence was established")
    p_link.add_argument("--confidence", default="asserted", choices=["asserted", "inferred", "conflicting"])
    p_link.add_argument("--source-record-id", default=None, help="optional pointer into the asserting source")
    p_link.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_wd = sub.add_parser("wikidata", help="fetch Wikidata entities and load their claims")
    p_wd.add_argument("qids", nargs="+", help="one or more Wikidata QIDs, e.g. Q42 Q350")
    p_wd.add_argument("--manifest", type=Path, default=Path("sources/wikidata.yaml"))
    p_wd.add_argument("--timeout", type=int, default=30)
    p_wd.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    args = parser.parse_args(argv)
    try:
        return _dispatch(args, parser)
    except BrokenPipeError:
        # `genealogy persons | head` closes stdout early; that is not an error.
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass
        return 0


def _dispatch(args, parser) -> int:
    if args.command == "init":
        return init(args.database)
    if args.command == "schema":
        return emit_schema()
    if args.command == "probe":
        return probe()
    if args.command == "ingest":
        return ingest(args.gedcom, args.source_id, args.database)
    if args.command == "person":
        return person(args.person_id, args.database)
    if args.command == "persons":
        return persons(args.database)
    if args.command == "wikidata":
        return wikidata(args.qids, args.manifest, args.database, args.timeout)
    if args.command == "link":
        return link(
            args.person_a,
            args.person_b,
            args.source_id,
            args.database,
            args.method,
            args.confidence,
            args.source_record_id,
        )
    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
