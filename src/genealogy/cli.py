"""The ``genealogy`` command line.

Phase 1 walking skeleton: create the local database and apply the canonical schema, emit the DDL,
probe the DuckDB build, ingest a GEDCOM, and answer "why do you believe this?" for a person.
"""

from __future__ import annotations

import argparse
import contextlib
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


def migrate_database(database: Path, assignments: list[str] | None = None) -> int:
    """Upgrade an existing database to the canonical schema, in place.

    Reports every step rather than a summary: "what did this do to my data" is the only
    question a migration has to answer well. A step that cannot proceed without a decision
    refuses and leaves the database untouched.
    """
    from .migrate import MigrationError, migrate

    values: dict[str, str] = {}
    for assignment in assignments or ():
        if "=" not in assignment or "." not in assignment.split("=", 1)[0]:
            print(f"error: --set wants table.column=value, got {assignment!r}", file=sys.stderr)
            return 2
        key, value = assignment.split("=", 1)
        values[key.strip()] = value
    try:
        steps = migrate(str(database), values)
    except MigrationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not steps:
        print(f"{database} is already at the canonical schema")
        return 0
    for step in steps:
        print(f"  {step}")
    print(f"migrated {database} ({len(steps)} step(s))")
    return 0


def emit_schema() -> int:
    """Print the canonical schema. Pipe it into anything that speaks SQL."""
    print(schema.ddl(), end="")
    return 0


def probe(out: Path, dry_run: bool) -> int:
    """Probe every source manifest URL and write the freshness index.

    A failed URL visibly demotes its entry's freshness badge instead of
    silently breaking the build. The generated index lives at
    ``catalog/index.json`` by default.
    """
    from .probe import probe_sources, write_index

    sources_root = Path("sources")
    if not sources_root.exists():
        print(f"error: {sources_root} does not exist", file=sys.stderr)
        return 1
    index = probe_sources(sources_root, dry_run=dry_run)
    if dry_run:
        for entry in index["entries"]:
            urls = entry.get("urls") or []
            print(f"{entry['id']}  freshness={entry['freshness']}  urls={len(urls)}")
        return 0
    write_index(index, out)
    failed = sum(1 for e in index["entries"] if e.get("freshness") == "failed")
    total = len(index["entries"])
    print(f"wrote {out} ({total} source(s), {failed} failed)")
    return 0


def backlog(root: Path, probe_index: Path, limit: int | None, method: str | None = None) -> int:
    """Print the catalogued sources that neither an adapter nor the search engine serves.

    Offline on purpose: the "does the endpoint answer" half of the ranking comes from the
    probe index the nightly run already writes, so this costs nothing per run and two runs
    over the same index agree.
    """
    from .backlog import build, render

    if not root.exists():
        print(f"error: {root} does not exist", file=sys.stderr)
        return 1
    rows, counts = build(root, Path(__file__).parent, probe_index, method)
    if not rows:
        print(
            f"no backlog: all {counts['total']} manifest(s) are served by an adapter "
            "or the generic search engine"
        )
        return 0
    print(render(rows, counts, limit))
    return 0


def browse_cmd(root: Path, host: str, port: int, probe_index: Path, offline: bool) -> int:
    """Serve the source catalog as a local web UI until interrupted."""
    from .browse import serve

    if not root.exists():
        print(f"error: {root} does not exist", file=sys.stderr)
        return 1

    fetch = None
    if offline:

        def _refuse(*_args, **_kwargs):
            raise OSError("offline mode: live previews are disabled; re-run without --offline")

        fetch = _refuse

    def announce(line: str) -> None:
        print(line, flush=True)

    try:
        return serve(
            root,
            host=host,
            port=port,
            project_root=Path.cwd(),
            probe_index=probe_index,
            announce=announce,
            fetch=fetch,
        )
    except OSError as exc:
        # A port already in use is the common failure here, and a traceback says less
        # about it than one line naming the address.
        print(f"error: could not serve on {host}:{port}: {exc}", file=sys.stderr)
        return 1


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
    if result.skipped_records:
        skipped = ", ".join(f"{n} {tag}" for tag, n in sorted(result.skipped_records.items()))
        print(f"skipped level-0 records: {skipped}")
    if result.skipped:
        print(f"skipped {len(result.skipped)} item(s) with a reason (unresolved or missing xref)")
    if result.unparsed_dates:
        values = ", ".join(sorted({item["value"] for item in result.unparsed_dates}))
        print(f"{len(result.unparsed_dates)} date(s) kept raw and flagged unparsed: {values}")
    return 0


def _open_query(database: Path):
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return None
    return _connect(database)


def place(place_id: str | None, database: Path) -> int:
    """Show one place's identifiers, links and pending candidates - or list the places.

    With no id it lists places, because the ids are opaque hashes and a command that
    cannot be used without first reading another command's output is a dead end. With
    an id it prints what the row is known *as*: every external identifier attached to
    it, every row it has been linked to, and any equivalence still awaiting a decision.
    """
    from . import places as places_module

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        if place_id is None:
            rows = conn.execute(
                "SELECT place_id, name, latitude, longitude, valid_from, valid_to "
                "FROM place ORDER BY name, place_id"
            ).fetchall()
            if not rows:
                print("no places in this database yet")
                return 0
            print(f"{len(rows)} place(s):")
            for pid, name, lat, lon, start, end in rows:
                point = f"{lat},{lon}" if lat is not None else "no coordinates"
                window = f"{start or '?'} to {end or '?'}"
                ids = ", ".join(
                    f"{scheme}:{value}"
                    for scheme, value, _source in places_module.identifiers_for(conn, pid)
                )
                print(f"  {pid}  {name}  ({window})  {point}{'  ' + ids if ids else ''}")
            return 0
        row = conn.execute(
            "SELECT place_id, name, latitude, longitude, parent_place_id, valid_from, valid_to "
            "FROM place WHERE place_id = ?",
            [place_id],
        ).fetchone()
        if row is None:
            print(f"error: no place with id {place_id}", file=sys.stderr)
            print("run `genealogy place` with no id to list them", file=sys.stderr)
            return 1
        pid, name, lat, lon, parent, start, end = row
        print(f"{name}  ({pid})")
        print(f"  coordinates: {f'{lat},{lon}' if lat is not None else 'none recorded'}")
        print(f"  valid: {start or '?'} to {end or '?'}")
        if parent:
            print(f"  parent place: {parent}")
        identifiers = places_module.identifiers_for(conn, pid)
        if identifiers:
            print("  known as:")
            for scheme, value, source in identifiers:
                print(f"    {scheme}:{value}  (asserted by {source})")
        else:
            print("  known as: nothing external - no identifier attached")
        links = places_module.links_for(conn, pid)
        if links:
            print("  same place as:")
            for other, method, confidence in links:
                other_name = conn.execute(
                    "SELECT name FROM place WHERE place_id = ?", [other]
                ).fetchone()
                print(
                    f"    {other}  {other_name[0] if other_name else ''}  ({method}, {confidence})"
                )
        pending = [
            row for row in places_module.list_candidates(conn, "pending") if pid in (row[1], row[3])
        ]
        if pending:
            print("  proposed as the same place as (awaiting a decision):")
            for (
                candidate_id,
                left,
                left_name,
                right,
                right_name,
                score,
                _m,
                evidence,
                _d,
            ) in pending:
                other = right if left == pid else left
                other_label = right_name if left == pid else left_name
                print(f"    {candidate_id}  {other}  {other_label}  score {score}  {evidence}")
    finally:
        conn.close()
    return 0


def resolve_place(recipe: Path, database: Path) -> int:
    """Run one place recipe and propose candidates. Never links anything.

    The mirror of ``resolve`` for people, and the same warning applies: matching code
    proposes, and only ``decide-place`` accepts.
    """
    from . import places as places_module

    if not recipe.exists():
        print(f"error: no recipe at {recipe}", file=sys.stderr)
        return 1
    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        proposed = places_module.resolve(conn, recipe)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(f"proposed {len(proposed)} new candidate(s) from {recipe}")
    for row in proposed:
        print(f"  {row['candidate_id']}  score {row['score']}  {row['evidence']}")
    return 0


def place_candidates(propose: bool, decision: str | None, database: Path) -> int:
    """List place candidates, optionally proposing first.

    ``--propose`` runs every recipe under ``joins/place/`` (deterministic first, then
    scored) and then lists. Both passes are offline: no network, no model. Neither writes
    a link, and neither resurrects a pair a person has already decided.
    """
    from . import places as places_module

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        if propose:
            proposed = places_module.resolve_defaults(conn)
            print(f"proposed {len(proposed)} new candidate(s)")
        rows = places_module.list_candidates(conn, decision)
        if not rows:
            print("no place candidates" + (f" with decision {decision}" if decision else ""))
            return 0
        for (
            candidate_id,
            left,
            left_name,
            right,
            right_name,
            score,
            method,
            evidence,
            state,
        ) in rows:
            print(f"{candidate_id}  [{state}]  score {score}  {method}")
            print(f"  {left}  {left_name}")
            print(f"  {right}  {right_name}")
            print(f"  {evidence}")
    finally:
        conn.close()
    return 0


def decide_place(candidate_id: str, decision: str, source_id: str | None, database: Path) -> int:
    """Accept or reject a place candidate. Accepting writes the place_link."""
    from . import places as places_module

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        places_module.decide(conn, candidate_id, decision, source_id)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    if decision == "accepted":
        print(f"accepted {candidate_id}: the two place rows are now linked")
    else:
        print(f"rejected {candidate_id}: it will not be proposed again")
    return 0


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


def report(person_id: str, database: Path, fmt: str, out: Path | None) -> int:
    """Render one person's evidence-linked timeline as Markdown or HTML."""
    from .report import render

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        text = render(conn, person_id, fmt)
    finally:
        conn.close()
    if text is None:
        print(f"error: no person with id {person_id}", file=sys.stderr)
        print("run `genealogy persons` to list ids", file=sys.stderr)
        return 1
    if out is not None:
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
    else:
        print(text, end="")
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


def link(
    person_a: str,
    person_b: str,
    source_id: str,
    database: Path,
    method: str,
    confidence: str,
    source_record_id: str | None,
) -> int:
    """Record that two person ids are the same individual."""
    from .links import add_link

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        link_id = add_link(
            conn, person_a, person_b, source_id, method, confidence, source_record_id
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(f"linked {person_a} and {person_b} as the same individual ({link_id})")
    return 0


def identify(person_id: str, scheme: str, value: str, source_id: str, database: Path) -> int:
    """Attach an external identifier to a person."""
    from .identity import add_identifier

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        add_identifier(conn, person_id, scheme, value, source_id)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(f"{person_id} is {scheme} {value}")
    return 0


def resolve(recipe: Path, database: Path) -> int:
    """Run a join recipe and propose candidates. Never merges anything."""
    from .identity import resolve as run_recipe

    if not recipe.exists():
        print(f"error: no recipe at {recipe}", file=sys.stderr)
        return 1
    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        proposed = run_recipe(conn, recipe)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    if not proposed:
        print("no new candidates; every match is already proposed or decided")
        return 0
    for candidate in proposed:
        print(
            f"{candidate['candidate_id']}  score {candidate['score']:.2f}  {candidate['evidence']}"
        )
        print(f"    {candidate['left_person_id']} ~ {candidate['right_person_id']}")
    print(f"\n{len(proposed)} candidate(s). Review with `genealogy candidates`.")
    return 0


def candidates(decision: str | None, database: Path) -> int:
    """List proposed equivalences and their review state."""
    from .identity import list_candidates

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        rows = list_candidates(conn, decision)
    finally:
        conn.close()
    if not rows:
        print("no candidates; run `genealogy resolve` first")
        return 0
    for cid, left, left_name, right, right_name, score, method, evidence, state in rows:
        print(f"{cid}  score {score:.2f}  [{state}]  ({method})")
        print(f"    {left_name or '(unnamed)'}  {left}")
        print(f"    {right_name or '(unnamed)'}  {right}")
        print(f"    why: {evidence}")
    print(f"\n{len(rows)} candidate(s). Decide with `genealogy decide <id> accept|reject`.")
    return 0


def decide(candidate_id: str, decision: str, source_id: str | None, database: Path) -> int:
    """Accept or reject a candidate. Accepting writes the person_link."""
    from .identity import decide as record_decision

    conn = _open_query(database)
    if conn is None:
        return 1
    try:
        record_decision(conn, candidate_id, decision, source_id)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    if decision == "accepted":
        print(f"accepted {candidate_id}: linked, and the report will now show both sides")
    else:
        print(f"rejected {candidate_id}: it will not be proposed again")
    return 0


def leads(person_id: str | None, source: str | None, database: Path) -> int:
    """List unreviewed name leads: name matches that are not evidence yet."""
    conn = _open_query(database)
    if conn is None:
        return 1
    # A lead is an assertion with the weak predicate, plus the record whose text
    # held the name. Read-only: listing a lead never changes it. The optional
    # filters are parameters, not interpolated text, so this stays one literal.
    sql = (
        "SELECT a.subject_id, a.object_id, a.source_id, p.canonical_name, r.title, "
        "       r.record_date, r.record_url, r.record_kind "
        "FROM assertion a "
        "JOIN record r ON r.record_id = a.object_id "
        "LEFT JOIN person p ON p.person_id = a.subject_id "
        "WHERE a.predicate = 'name_lead' "
        "  AND (? IS NULL OR a.subject_id = ?) "
        "  AND (? IS NULL OR a.source_id = ?) "
        "ORDER BY p.canonical_name, a.subject_id, r.record_date, a.source_id"
    )
    params: list[object] = [person_id, person_id, source, source]
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    if not rows:
        scope = f" for {person_id}" if person_id else ""
        print(f"no unreviewed leads{scope}; nothing is waiting on a name match")
        return 0
    for subject, object_id, source_id, name, title, record_date, url, record_kind in rows:
        print(f"{name or '(unnamed)'}  {subject}")
        print(f"    {title or object_id}  {record_date or 'undated'}  [{record_kind or 'unknown'}]")
        print(f"    from {source_id}: {url or '(no url)'}")
        print(
            "    accept with: genealogy accept-lead "
            f"--person {subject} --record {object_id} --source {source_id}"
        )
    print(f"\n{len(rows)} lead(s) awaiting review. None of them are counted as citations.")
    return 0


def review_lead(
    person_id: str,
    record_id: str,
    source_id: str,
    decision: str,
    database: Path,
) -> int:
    """Promote a name lead to a mention, or record that it was rejected. The gate."""
    conn = _open_query(database)
    if conn is None:
        return 1
    # Both statements are spelled out rather than built from a shared fragment:
    # SQL assembled by string interpolation is exactly what the SQL quality gate
    # exists to prevent, and a two-line duplication is cheaper than an exemption.
    #
    # Both decisions are predicate rewrites, never a delete. ``assertion_id`` is
    # the identity the claim was written with, and it is deliberately left alone
    # here: the search engine recomputes it from the same parts on every run, so
    # a row that keeps its id makes the next run a no-op. Deleting the row would
    # instead let the engine write the lead again and ask a human to judge a
    # record they had already judged - the rejection has to be durable to mean
    # anything.
    accept_sql = (
        "UPDATE assertion SET predicate = 'mentioned_in' "
        "WHERE predicate = 'name_lead' AND subject_id = ? AND object_id = ? AND source_id = ?"
    )
    reject_sql = (
        "UPDATE assertion SET predicate = 'name_lead_rejected' "
        "WHERE predicate = 'name_lead' AND subject_id = ? AND object_id = ? AND source_id = ?"
    )
    params = [person_id, record_id, source_id]
    try:
        if decision == "accept":
            # Promoting rewrites the predicate: the claim becomes a mention, and
            # the report stops calling it a lead. The record row is untouched.
            conn.execute(accept_sql, params)
        else:
            # Rejecting keeps the claim as a rejected lead rather than removing
            # it, so the judgement survives and re-running the search engine does
            # not surface the same artifact for a second review. Nothing renders
            # it: a rejection is a note to the next reader, not a claim.
            conn.execute(reject_sql, params)
        changed = conn.execute(
            "SELECT count(*) FROM assertion WHERE subject_id = ?", [person_id]
        ).fetchone()[0]
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    if decision == "accept":
        print(
            f"accepted lead {source_id}:{record_id} for {person_id} - "
            "it now renders as a mention, not a lead"
        )
    else:
        print(
            f"rejected lead {source_id}:{record_id} for {person_id} - "
            "recorded as rejected: it will not be listed again and never renders as a claim"
        )
    print(f"  {person_id} now has {changed} assertion(s)")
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
    if result.skipped:
        skipped_details = "; ".join(
            f"{entry['qid']} ({entry['reason']})" for entry in result.skipped
        )
        print(
            f"ingested {len(qids)} Wikidata entities: {counts}; "
            f"skipped {len(result.skipped)}: {skipped_details}"
        )
    else:
        print(f"ingested {len(qids)} Wikidata entities: {counts}")
    return 0


def export_package_cmd(directory: Path, database: Path) -> int:
    """Write a Frictionless Data Package of the derived dataset into ``directory``."""
    from .package import export_package as _export

    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    try:
        result = _export(database, directory)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    counts = (
        ", ".join(f"{n} {table}" for table, n in result["row_counts"].items() if n) or "no rows"
    )
    version = result.get("version", "")
    version_suffix = f"; version {version}" if version else ""
    print(f"wrote {directory} ({len(result['resources'])} resource(s); {counts}{version_suffix})")
    return 0


def registry_cmd(directory: Path, out: Path | None = None) -> int:
    """Index the exported packages under ``directory`` into one index file."""
    from .registry import RegistryError, write_index

    target = out if out is not None else directory / "index.json"
    try:
        index = write_index(directory, target)
    except RegistryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {target} ({index['count']} package(s))")
    return 0


def import_package_cmd(directory: Path, database: Path) -> int:
    """Load a Frictionless Data Package into a fresh DuckDB."""
    from .package import PackageError
    from .package import import_package as _import

    try:
        result = _import(directory, database)
    except PackageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    counts = (
        ", ".join(f"{n} {table}" for table, n in result["row_counts"].items() if n) or "no rows"
    )
    print(f"loaded {directory} into {database} ({counts})")
    return 0


def chronicling(person_id: str, manifest: Path, database: Path, timeout: int | None) -> int:
    """Search Chronicling America for mentions of one person and load them."""
    from .chronicling import ingest_person
    from .ingest import insert

    if not manifest.exists():
        print(f"error: manifest {manifest} does not exist", file=sys.stderr)
        return 1
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    conn = _connect(database)
    try:
        try:
            result = ingest_person(conn, person_id, manifest, timeout)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        try:
            insert(conn, result, "chronicling_america")
        except Exception as exc:
            print(f"error: inserting rows failed: {exc}", file=sys.stderr)
            return 1
    finally:
        conn.close()
    counts = ", ".join(f"{n} {table}" for table, n in result.counts.items() if n)
    if not counts:
        print(f"no mentions found for {person_id}")
        return 0
    print(f"chronicling america mentions for {person_id}: {counts}")
    return 0


def search_cmd(person_id: str, source_id: str, database: Path, timeout: int | None) -> int:
    """Search a catalogued source for mentions of one person and load them.

    The source is identified by its manifest id (e.g. internet_archive, nara_catalog).
    The engine reads the manifest's search: block and does the work; nothing about
    a particular source lives in Python.
    """
    import yaml

    from .ingest import insert
    from .search import ingest_person as search_ingest_person

    # Find the manifest for this source_id. Manifests that fail to parse are
    # named rather than skipped: a malformed manifest and an absent source must
    # not produce the same message.
    sources_root = Path("sources")
    if not sources_root.exists():
        print(
            f"error: {sources_root} does not exist; run from the repository root",
            file=sys.stderr,
        )
        return 1
    manifest_path = None
    unreadable: list[str] = []
    scanned = 0
    for path in sorted(sources_root.rglob("*.yaml")):
        scanned += 1
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            unreadable.append(f"{path} ({exc.__class__.__name__})")
            continue
        if isinstance(data, dict) and data.get("id") == source_id:
            manifest_path = path
            break
    if manifest_path is None:
        detail = f" ({len(unreadable)} unreadable: {', '.join(unreadable)})" if unreadable else ""
        print(
            f"error: no manifest with id {source_id!r} among {scanned} scanned in {sources_root}{detail}",
            file=sys.stderr,
        )
        return 1
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    conn = _connect(database)
    try:
        try:
            result = search_ingest_person(conn, person_id, manifest_path, timeout)
        except ValueError as exc:
            # Auth failure or other config error.
            print(f"error: {exc}", file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        try:
            insert(conn, result, source_id)
        except Exception as exc:
            print(f"error: inserting rows failed: {exc}", file=sys.stderr)
            return 1
    finally:
        conn.close()
    counts = ", ".join(f"{n} {table}" for table, n in result.counts.items() if n)
    if not counts:
        print(f"no name leads found for {person_id} in {source_id}; nothing written")
        return 0
    print(
        f"{source_id}: {counts} for {person_id}. These are name leads, not citations; "
        f"review with `genealogy leads --person {person_id} --source {source_id}`"
    )
    return 0


def viaf(name: str, manifest: Path, database: Path, timeout: int | None) -> int:
    """Search VIAF for authority clusters matching a name and load them."""
    from .ingest import insert
    from .viaf import load_manifest as viaf_load_manifest
    from .viaf import search_names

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
        manifest_data = viaf_load_manifest(manifest)
        result = search_names(name, manifest_data, timeout)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    conn = _connect(database)
    try:
        try:
            insert(conn, result, "viaf")
        except Exception as exc:
            print(f"error: inserting rows failed: {exc}", file=sys.stderr)
            return 1
    finally:
        conn.close()
    counts = ", ".join(f"{n} {table}" for table, n in result.counts.items() if n)
    if not counts:
        print(f"no VIAF clusters found for {name!r}")
        return 0
    if result.skipped:
        truncated = [s for s in result.skipped if s.get("reason") == "truncated"]
        if truncated:
            t = truncated[0]
            print(
                f"note: VIAF reports {t['numberOfRecords']} total clusters, "
                f"adapter returned {t['returned']} (page limit)"
            )
    print(f"VIAF clusters for {name!r}: {counts}")
    return 0


def gnd(
    person_id: str, manifest: Path, database: Path, timeout: int | None, size: int | None
) -> int:
    """Look up one person's name in GND and load the authority candidates.

    A candidate is not a link: the adapter writes a ``person_identifier``
    row and birth/death assertions for each match, but does NOT write a
    ``person_link`` row. A human decides the equivalence via
    ``genealogy decide``.
    """
    from .gnd import ingest_person as gnd_ingest

    if not manifest.exists():
        print(f"error: manifest {manifest} does not exist", file=sys.stderr)
        return 1
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    conn = _connect(database)
    try:
        try:
            result = gnd_ingest(conn, person_id, manifest, timeout, size)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    finally:
        conn.close()
    counts = ", ".join(f"{n} {table}" for table, n in result.counts.items() if n)
    if not counts:
        print(f"no GND candidates found for {person_id}")
        return 0
    print(f"GND candidates for {person_id}: {counts}")
    if result.skipped:
        for entry in result.skipped:
            reason = entry.get("reason", "")
            if reason == "truncated_page":
                print(
                    f"  note: {entry.get('total_items')} records in GND, "
                    f"{entry.get('returned')} returned on this page"
                )
            else:
                print(f"  skipped: {reason}")
    return 0


def ohm_cmd(
    place: str,
    date: str,
    bbox: str,
    manifest: Path,
    database: Path,
    timeout: int | None,
) -> int:
    """Resolve one place name as of one date through OpenHistoricalMap.

    The bbox is required because Overpass has no sensible global default and the
    adapter carries no geography in code. A miss prints as a miss: OHM's dates are
    user-entered and approximate, and Overpass compares them as strings, so "no
    feature matched" is never rendered as evidence that the place did not exist.
    """
    from .ingest import insert
    from .ohm import load_manifest, resolve_place

    if not manifest.exists():
        print(f"error: manifest {manifest} does not exist", file=sys.stderr)
        return 1
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    manifest_data = load_manifest(manifest)
    try:
        result, found = resolve_place(place, date, bbox, manifest_data, timeout=timeout)
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    conn = _connect(database)
    try:
        insert(conn, result, "openhistoricalmap")
    except Exception as exc:
        print(f"error: inserting rows failed: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    print(
        f"ohm: {place!r} as of {date} - {len(result.places)} place(s), {len(result.skipped)} skipped"
    )
    by_place = {a["subject_id"]: a["source_record_id"] for a in result.assertions}
    for row in result.places:
        window = f"{row['valid_from'] or '?'} to {row['valid_to'] or '?'}"
        print(
            f"  {row['name']} ({window}) {row['latitude']},{row['longitude']}"
            f"  {by_place.get(row['place_id'], '')}"
        )
    for entry in result.skipped:
        print(f"  skipped: {entry['name']!r} - {entry['reason']}")
    if found["truncated"]:
        print(
            f"  note: the query returned the manifest's cap of {found['cap']} element(s), "
            f"so this list may be cut short - narrow the bbox or raise params.row_cap"
        )
    if found["returned"] == 0:
        print(
            "  no OHM feature matched this name in this window at this date. "
            "That is a miss, not evidence the place did not exist: OHM's dates are "
            "approximate and Overpass compares them as strings."
        )
    if found["copyright"]:
        print(f"  {found['copyright']}")
    return 0


def geonames_cmd(manifest: Path, database: Path, person_id: str | None) -> int:
    """Resolve place strings to coordinates via the GeoNames bulk dump.

    When ``person_id`` is given, resolve only the places that person's events name.
    Otherwise, resolve every place in the database.
    """
    from .geonames import (
        load_dump,
        load_manifest,
        manifest_tiers,
        places_from_db,
        resolve_places,
        summarise_skips,
    )
    from .ingest import insert

    if not manifest.exists():
        print(f"error: manifest {manifest} does not exist", file=sys.stderr)
        return 1
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    conn = _connect(database)
    try:
        manifest_data = load_manifest(manifest)
        try:
            index = load_dump(manifest_data)
        except FileNotFoundError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if person_id is not None:
            # Resolve only the places this person's events name
            place_ids = conn.execute(
                "SELECT DISTINCT p.place_id, p.name FROM place p "
                "JOIN event e ON e.place_id = p.place_id "
                "JOIN participation pt ON pt.event_id = e.event_id "
                "WHERE pt.person_id = ?",
                [person_id],
            ).fetchall()
            places = [{"place_id": row[0], "name": row[1]} for row in place_ids]
        else:
            places = places_from_db(conn)
        result = resolve_places(places, index, manifest_data)
        try:
            insert(conn, result, "geonames")
        except Exception as exc:
            print(f"error: inserting rows failed: {exc}", file=sys.stderr)
            return 1
    finally:
        conn.close()
    resolved = len(result.assertions)
    skipped = len(result.skipped)
    scope = f" for person {person_id}" if person_id else ""
    print(f"geonames: resolved {resolved} place(s), skipped {skipped}{scope}")
    if result.assertions:
        # Which tier matched is the point of the ladder: a hit count that rose
        # because the bare name answered is a different result from one that rose
        # at the exact match, and the totals alone cannot tell the two apart.
        labels = {tier["method"]: tier["name"] for tier in manifest_tiers(manifest_data)}
        counts: dict[str, int] = {}
        for assertion in result.assertions:
            tier_name = labels.get(assertion["method"], assertion["method"])
            counts[tier_name] = counts.get(tier_name, 0) + 1
        print("  resolved by tier:")
        for tier_name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
            print(f"    {count:4d}  {tier_name}")
    if result.skipped:
        print("  skipped by reason:")
        for category, count in summarise_skips(result.skipped):
            print(f"    {count:4d}  {category}")
        for entry in result.skipped:
            print(f"  skipped: {entry['name']!r} - {entry['reason']}")
    return 0


def nyc_burials(
    person_id: str,
    manifest: Path,
    database: Path,
    date_start: str | None,
    date_end: str | None,
    timeout: int | None,
) -> int:
    """Search NYC Hart Island burial records for one person and load them."""
    from .ingest import insert
    from .nyc_burials import ingest_person

    if not manifest.exists():
        print(f"error: manifest {manifest} does not exist", file=sys.stderr)
        return 1
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    conn = _connect(database)
    try:
        try:
            result = ingest_person(conn, person_id, manifest, date_start, date_end, timeout)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        try:
            insert(conn, result, "nyc_municipal_burial_records")
        except Exception as exc:
            print(f"error: inserting rows failed: {exc}", file=sys.stderr)
            return 1
    finally:
        conn.close()
    counts = ", ".join(f"{n} {table}" for table, n in result.counts.items() if n)
    if not counts:
        print(f"no burial records found for {person_id}")
        return 0
    print(f"nyc hart island burial records for {person_id}: {counts}")
    return 0


def freebmd(person_id: str, manifest: Path, database: Path, timeout: int | None) -> int:
    """Search FreeBMD for civil registration index entries for one person and load them."""
    from .freebmd import ingest_person
    from .ingest import insert

    if not manifest.exists():
        print(f"error: manifest {manifest} does not exist", file=sys.stderr)
        return 1
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    conn = _connect(database)
    try:
        try:
            result = ingest_person(conn, person_id, manifest, timeout)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        try:
            insert(conn, result, "freebmd")
        except Exception as exc:
            print(f"error: inserting rows failed: {exc}", file=sys.stderr)
            return 1
    finally:
        conn.close()
    counts = ", ".join(f"{n} {table}" for table, n in result.counts.items() if n)
    if not counts:
        # Distinguish "the source has nothing" from "we never asked": the second
        # is not evidence about the person and must not read like the first.
        no_query = [s for s in result.skipped if s.get("reason") == "no_dated_event"]
        if no_query:
            print(f"not searched: {no_query[0]['detail']}")
            return 0
        print(f"no index entries found for {person_id}")
        return 0
    print(f"freebmd index entries for {person_id}: {counts}")
    if result.skipped:
        for skip in result.skipped:
            if skip.get("reason") == "row_cap_exceeded":
                print(f"  warning: row cap exceeded (cap={skip['cap']}, hits={skip['hits']})")
    return 0


def usgenweb(person_id: str, manifest: Path, database: Path, timeout: int | None) -> int:
    """Search the USGenWeb Archives for transcriptions naming one person and load them."""
    from .ingest import insert
    from .usgenweb import ingest_person

    if not manifest.exists():
        print(f"error: manifest {manifest} does not exist", file=sys.stderr)
        return 1
    if not database.exists():
        print(
            f"error: {database} does not exist; run `genealogy init --database {database}` first",
            file=sys.stderr,
        )
        return 1
    conn = _connect(database)
    try:
        try:
            result = ingest_person(conn, person_id, manifest, timeout)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        try:
            insert(conn, result, "usgenweb_cemeteries")
        except Exception as exc:
            print(f"error: inserting rows failed: {exc}", file=sys.stderr)
            return 1
    finally:
        conn.close()
    counts = ", ".join(f"{n} {table}" for table, n in result.counts.items() if n)
    if not counts:
        print(f"no USGenWeb transcriptions found for {person_id}")
        return 0
    print(
        f"usgenweb archives leads for {person_id}: {counts}. These are name leads, not "
        f"citations; review with `genealogy leads --person {person_id} --source usgenweb_cemeteries`"
    )
    if result.skipped:
        for skip in result.skipped:
            if skip.get("reason") == "row_cap_exceeded":
                print(f"  warning: row cap exceeded (cap={skip['cap']}, hits={skip['hits']})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="genealogy",
        description="Origin Tree  -  a genealogy data layer that keeps provenance on every assertion",
    )
    parser.add_argument("--version", action="version", version=f"genealogy {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="create the local database and load the canonical schema")
    p_init.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    sub.add_parser("schema", help="print the canonical schema as SQL DDL")

    p_migrate = sub.add_parser(
        "migrate", help="upgrade an existing database to the canonical schema, in place"
    )
    p_migrate.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))
    p_migrate.add_argument(
        "--set",
        dest="assignments",
        action="append",
        metavar="TABLE.COLUMN=VALUE",
        help="value for a NOT NULL column the old table lacks; repeatable, never guessed",
    )

    p_probe = sub.add_parser(
        "probe",
        help="probe every source manifest URL and write the freshness index",
    )
    p_probe.add_argument(
        "--database",
        type=Path,
        default=Path("genealogy.duckdb"),
        help=argparse.SUPPRESS,
    )
    p_probe.add_argument(
        "--out",
        type=Path,
        default=Path("catalog/index.json"),
        help="where to write the generated index (default: catalog/index.json)",
    )
    p_probe.add_argument(
        "--dry-run",
        action="store_true",
        help="list what would be probed without making network calls",
    )

    p_backlog = sub.add_parser(
        "backlog",
        help="rank catalogued sources that have no adapter and no search block",
    )
    p_backlog.add_argument(
        "--root",
        type=Path,
        default=Path("sources"),
        help="manifest root to read (default: sources)",
    )
    p_backlog.add_argument(
        "--probe",
        type=Path,
        default=Path("catalog/index.json"),
        help="probe index the nightly run wrote (default: catalog/index.json)",
    )
    p_backlog.add_argument(
        "--method",
        default=None,
        help="only entries whose manifest declares this acquisition method, e.g. api",
    )
    p_backlog.add_argument(
        "--limit",
        type=int,
        default=None,
        help="show only the top N entries of the ranked list",
    )

    p_browse = sub.add_parser("browse", help="serve the source catalog as a local web UI")
    p_browse.add_argument(
        "--sources",
        type=Path,
        default=Path("sources"),
        help="manifest root to read (default: sources)",
    )
    p_browse.add_argument("--host", default="127.0.0.1", help="address to bind")
    p_browse.add_argument("--port", type=int, default=8765, help="port to listen on")
    p_browse.add_argument(
        "--probe",
        type=Path,
        default=Path("catalog/index.json"),
        help="probe index to read for freshness (default: catalog/index.json)",
    )
    p_browse.add_argument(
        "--offline",
        action="store_true",
        help="serve the pages but refuse to fetch live previews",
    )

    p_ingest = sub.add_parser("ingest", help="load a GEDCOM into the canonical tables")
    p_ingest.add_argument("--gedcom", type=Path, required=True)
    p_ingest.add_argument(
        "--source-id", required=True, help="catalog id for the file, e.g. waugh-ged"
    )
    p_ingest.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_person = sub.add_parser("person", help="print every assertion about one person")
    p_person.add_argument("person_id")
    p_person.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_report = sub.add_parser(
        "report", help="render one person's evidence-linked timeline as Markdown or HTML"
    )
    p_report.add_argument("person_id")
    p_report.add_argument(
        "--format",
        choices=["markdown", "html"],
        default="markdown",
        help="output format; markdown is the default",
    )
    p_report.add_argument(
        "--out", type=Path, default=None, help="write to this file instead of stdout"
    )
    p_report.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_persons = sub.add_parser("persons", help="list every person in the database")
    p_persons.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_link = sub.add_parser("link", help="record that two person ids are the same individual")
    p_link.add_argument("person_a")
    p_link.add_argument("person_b")
    p_link.add_argument(
        "--source-id", required=True, help="who asserts the link, e.g. curator:josh"
    )
    p_link.add_argument(
        "--method", default="manual_curated", help="how the equivalence was established"
    )
    p_link.add_argument(
        "--confidence", default="asserted", choices=["asserted", "inferred", "conflicting"]
    )
    p_link.add_argument(
        "--source-record-id", default=None, help="optional pointer into the asserting source"
    )
    p_link.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_wd = sub.add_parser("wikidata", help="fetch Wikidata entities and load their claims")
    p_wd.add_argument("qids", nargs="+", help="one or more Wikidata QIDs, e.g. Q42 Q350")
    p_wd.add_argument("--manifest", type=Path, default=Path("sources/wikidata.yaml"))
    p_wd.add_argument("--timeout", type=int, default=30)
    p_wd.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_ca = sub.add_parser(
        "chronicling", help="search Chronicling America for mentions of one person"
    )
    p_ca.add_argument("person_id")
    p_ca.add_argument("--manifest", type=Path, default=Path("sources/chronicling-america.yaml"))
    p_ca.add_argument("--timeout", type=int, default=None, help="override the manifest timeout")
    p_ca.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_search = sub.add_parser(
        "search", help="search a catalogued source for mentions of one person"
    )
    p_search.add_argument("person_id")
    p_search.add_argument(
        "--source", required=True, help="source manifest id, e.g. internet_archive"
    )
    p_search.add_argument("--timeout", type=int, default=None, help="override the manifest timeout")
    p_search.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_identify = sub.add_parser("identify", help="attach an external identifier to a person")
    p_identify.add_argument("person_id")
    p_identify.add_argument("--scheme", required=True, help="wikidata, familysearch, loc, viaf")
    p_identify.add_argument("--value", required=True, help="the identifier itself, e.g. Q42")
    p_identify.add_argument("--source-id", required=True, help="who asserts this identifier")
    p_identify.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_resolve = sub.add_parser("resolve", help="run a join recipe and propose candidates")
    p_resolve.add_argument(
        "--recipe",
        type=Path,
        default=Path("joins/identity/deterministic.yaml"),
    )
    p_resolve.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_cand = sub.add_parser("candidates", help="list proposed equivalences and their review state")
    p_cand.add_argument(
        "--decision",
        default="pending",
        choices=["pending", "accepted", "rejected", "all"],
    )
    p_cand.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_decide = sub.add_parser("decide", help="accept or reject a candidate")
    p_decide.add_argument("candidate_id")
    p_decide.add_argument("decision", choices=["accept", "reject"])
    p_decide.add_argument(
        "--source-id", default=None, help="required to accept: a link names who asserted it"
    )
    p_decide.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_leads = sub.add_parser(
        "leads", help="list unreviewed name leads (name matches that are not evidence)"
    )
    p_leads.add_argument("--person", default=None, help="only this person id")
    p_leads.add_argument("--source", default=None, help="only this source manifest id")
    p_leads.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_accept_lead = sub.add_parser(
        "accept-lead", help="promote a name lead to a mention once a human has read it"
    )
    p_accept_lead.add_argument("--person", required=True, help="the person the lead is about")
    p_accept_lead.add_argument(
        "--record", required=True, help="the record id the name was found in"
    )
    p_accept_lead.add_argument("--source", required=True, help="the source manifest id")
    p_accept_lead.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_reject_lead = sub.add_parser(
        "reject-lead", help="record that a name lead is the wrong person"
    )
    p_reject_lead.add_argument("--person", required=True)
    p_reject_lead.add_argument("--record", required=True)
    p_reject_lead.add_argument("--source", required=True)
    p_reject_lead.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_export = sub.add_parser(
        "export",
        help="write the derived dataset as a Frictionless Data Package",
    )
    p_export.add_argument("directory", type=Path, help="where to write the package")
    p_export.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_import = sub.add_parser(
        "import-package",
        help="load a Frictionless Data Package into a fresh DuckDB",
    )
    p_import.add_argument("directory", type=Path, help="the package directory to read")
    p_import.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_registry = sub.add_parser(
        "registry",
        help="index exported packages into one index file",
    )
    p_registry.add_argument("directory", type=Path, help="directory holding exported packages")
    p_registry.add_argument(
        "--out",
        type=Path,
        default=None,
        help="where to write the index (default: DIRECTORY/index.json)",
    )

    p_viaf = sub.add_parser("viaf", help="search VIAF for authority clusters matching a name")
    p_viaf.add_argument("name", help="the name to search for, e.g. 'William Waugh'")
    p_viaf.add_argument(
        "--manifest",
        type=Path,
        default=Path("sources/global/identifiers/viaf.yaml"),
    )
    p_viaf.add_argument("--timeout", type=int, default=None, help="override the manifest timeout")
    p_viaf.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_gnd = sub.add_parser(
        "gnd", help="look up one person's name in the GND authority file and load candidates"
    )
    p_gnd.add_argument("person_id")
    p_gnd.add_argument("--manifest", type=Path, default=Path("sources/de/identifiers/gnd.yaml"))
    p_gnd.add_argument("--timeout", type=int, default=None, help="override the manifest timeout")
    p_gnd.add_argument("--size", type=int, default=None, help="override the manifest's page size")
    p_gnd.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_gn = sub.add_parser(
        "geonames",
        help="resolve place strings to coordinates via the GeoNames bulk dump",
    )
    p_gn.add_argument(
        "person_id",
        nargs="?",
        default=None,
        help="optional person id; when given, resolve only that person's places",
    )
    p_gn.add_argument(
        "--manifest",
        type=Path,
        default=Path("sources/global/geospatial/geonames.yaml"),
    )
    p_gn.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_place = sub.add_parser(
        "place",
        help="show one place's identifiers and links, or list the places",
    )
    p_place.add_argument(
        "place_id",
        nargs="?",
        default=None,
        help="omit to list every place and its identifiers",
    )
    p_place.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_resolve_place = sub.add_parser(
        "resolve-place",
        help="run a place join recipe and propose candidates (never links them)",
    )
    p_resolve_place.add_argument(
        "--recipe",
        type=Path,
        default=Path("joins/place/scored.yaml"),
    )
    p_resolve_place.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_place_candidates = sub.add_parser(
        "place-candidates",
        help="list place equivalences awaiting a decision",
    )
    p_place_candidates.add_argument(
        "--propose",
        action="store_true",
        help="propose candidates from shared identifiers first (deterministic, offline)",
    )
    p_place_candidates.add_argument(
        "--decision",
        choices=["pending", "accepted", "rejected"],
        default="pending",
        help="filter by decision state (default: pending)",
    )
    p_place_candidates.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_decide_place = sub.add_parser(
        "decide-place",
        help="accept or reject a place candidate; accepting writes the place_link",
    )
    p_decide_place.add_argument("candidate_id")
    p_decide_place.add_argument("decision", choices=["accept", "reject"])
    p_decide_place.add_argument(
        "--source-id",
        default=None,
        help="who is asserting the link; required to accept",
    )
    p_decide_place.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_ohm = sub.add_parser(
        "ohm",
        help="resolve a place name as of a date through OpenHistoricalMap",
    )
    p_ohm.add_argument("place", help="the historical place name, as the source spells it")
    p_ohm.add_argument(
        "--date",
        required=True,
        help="the year the place is being resolved as of, e.g. 1852",
    )
    p_ohm.add_argument(
        "--bbox",
        required=True,
        help="bounding box to search, as minlat,minlon,maxlat,maxlon (Overpass has no global default)",
    )
    p_ohm.add_argument(
        "--manifest",
        type=Path,
        default=Path("sources/global/geospatial/openhistoricalmap.yaml"),
    )
    p_ohm.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))
    p_ohm.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="override the manifest's Overpass timeout in seconds",
    )

    p_nyc = sub.add_parser(
        "nyc-burials",
        help="search NYC Hart Island burial records for one person",
    )
    p_nyc.add_argument("person_id")
    p_nyc.add_argument(
        "--manifest",
        type=Path,
        default=Path("sources/us/cemeteries/nyc-municipal-burial-records.yaml"),
    )
    p_nyc.add_argument(
        "--date-start",
        default=None,
        help="narrow the search to deaths on or after this date (YYYY-MM-DD)",
    )
    p_nyc.add_argument(
        "--date-end",
        default=None,
        help="narrow the search to deaths on or before this date (YYYY-MM-DD)",
    )
    p_nyc.add_argument("--timeout", type=int, default=None, help="override the manifest timeout")
    p_nyc.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_fb = sub.add_parser(
        "freebmd", help="search FreeBMD for civil registration index entries for one person"
    )
    p_fb.add_argument("person_id")
    p_fb.add_argument(
        "--manifest",
        type=Path,
        default=Path("sources/uk/vital-records/freebmd.yaml"),
    )
    p_fb.add_argument("--timeout", type=int, default=None, help="override the manifest timeout")
    p_fb.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    p_usgw = sub.add_parser(
        "usgenweb", help="search the USGenWeb Archives for transcriptions naming one person"
    )
    p_usgw.add_argument("person_id")
    p_usgw.add_argument(
        "--manifest",
        type=Path,
        default=Path("sources/us/cemeteries/usgenweb-cemeteries.yaml"),
    )
    p_usgw.add_argument("--timeout", type=int, default=None, help="override the manifest timeout")
    p_usgw.add_argument("--database", type=Path, default=Path("genealogy.duckdb"))

    args = parser.parse_args(argv)
    try:
        return _dispatch(args, parser)
    except BrokenPipeError:
        # `genealogy persons | head` closes stdout early; that is not an error.
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


def _dispatch(args, parser) -> int:
    if args.command == "init":
        return init(args.database)
    if args.command == "schema":
        return emit_schema()
    if args.command == "migrate":
        return migrate_database(args.database, args.assignments)
    if args.command == "probe":
        return probe(args.out, args.dry_run)
    if args.command == "backlog":
        return backlog(args.root, args.probe, args.limit, args.method)
    if args.command == "browse":
        return browse_cmd(args.sources, args.host, args.port, args.probe, args.offline)
    if args.command == "ingest":
        return ingest(args.gedcom, args.source_id, args.database)
    if args.command == "person":
        return person(args.person_id, args.database)
    if args.command == "report":
        return report(args.person_id, args.database, args.format, args.out)
    if args.command == "persons":
        return persons(args.database)
    if args.command == "wikidata":
        return wikidata(args.qids, args.manifest, args.database, args.timeout)
    if args.command == "chronicling":
        return chronicling(args.person_id, args.manifest, args.database, args.timeout)
    if args.command == "search":
        return search_cmd(args.person_id, args.source, args.database, args.timeout)
    if args.command == "identify":
        return identify(args.person_id, args.scheme, args.value, args.source_id, args.database)
    if args.command == "resolve":
        return resolve(args.recipe, args.database)
    if args.command == "candidates":
        return candidates(None if args.decision == "all" else args.decision, args.database)
    if args.command == "decide":
        decision = "accepted" if args.decision == "accept" else "rejected"
        return decide(args.candidate_id, decision, args.source_id, args.database)
    if args.command == "leads":
        return leads(args.person, args.source, args.database)
    if args.command == "accept-lead":
        return review_lead(args.person, args.record, args.source, "accept", args.database)
    if args.command == "reject-lead":
        return review_lead(args.person, args.record, args.source, "reject", args.database)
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
    if args.command == "export":
        return export_package_cmd(args.directory, args.database)
    if args.command == "import-package":
        return import_package_cmd(args.directory, args.database)
    if args.command == "registry":
        return registry_cmd(args.directory, args.out)
    if args.command == "viaf":
        return viaf(args.name, args.manifest, args.database, args.timeout)
    if args.command == "gnd":
        return gnd(args.person_id, args.manifest, args.database, args.timeout, args.size)
    if args.command == "place":
        return place(args.place_id, args.database)
    if args.command == "resolve-place":
        return resolve_place(args.recipe, args.database)
    if args.command == "place-candidates":
        return place_candidates(args.propose, args.decision, args.database)
    if args.command == "decide-place":
        decision = "accepted" if args.decision == "accept" else "rejected"
        return decide_place(args.candidate_id, decision, args.source_id, args.database)
    if args.command == "ohm":
        return ohm_cmd(
            args.place,
            args.date,
            args.bbox,
            args.manifest,
            args.database,
            args.timeout,
        )
    if args.command == "geonames":
        return geonames_cmd(args.manifest, args.database, args.person_id)
    if args.command == "nyc-burials":
        return nyc_burials(
            args.person_id,
            args.manifest,
            args.database,
            args.date_start,
            args.date_end,
            args.timeout,
        )
    if args.command == "freebmd":
        return freebmd(args.person_id, args.manifest, args.database, args.timeout)
    if args.command == "usgenweb":
        return usgenweb(args.person_id, args.manifest, args.database, args.timeout)
    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
