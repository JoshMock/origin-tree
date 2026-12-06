"""Gates that rebuild the demo database and render its committed artifacts."""
from __future__ import annotations

from pathlib import Path

from . import ROOT, WARNINGS, Failure, _run


REPORT_RENDER_BUDGET_SECONDS = 2.0


def _genealogy(*args: str) -> tuple[int, str]:
    code, out = _run(["uv", "run", "genealogy", *args])
    return code, out


def _demo_subject_id(db_path: Path) -> str:
    """The person the demo renders: most assertions, tie-broken by id.

    The same query `mise run demo` uses. Duplicating it is the point - if the two drift, this
    check compares against a report about a different person and fails for the wrong reason.
    """
    import duckdb

    conn = duckdb.connect(str(db_path), read_only=True)
    try:
        row = conn.execute(
            "SELECT subject_id FROM assertion GROUP BY subject_id ORDER BY count(*) DESC, subject_id LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    return row[0] if row else ""


def _table_counts(db_path: Path) -> tuple[dict[str, int], list[str]]:
    import duckdb

    conn = duckdb.connect(str(db_path), read_only=True)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT table_name FROM information_schema.tables ORDER BY table_name"
            ).fetchall()
        ]
        counts = {
            name: conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name in tables
        }
        people = sorted(
            row[0]
            for row in conn.execute("SELECT person_id FROM person ORDER BY person_id").fetchall()
        )
    finally:
        conn.close()
    return counts, people


def check_ingest_is_idempotent_and_reports_reproduce() -> None:
    """Rebuild the demo twice from the cached GEDCOM and compare against the committed pair.

    Two silent failures this catches. A double ingest that duplicates rows passes every
    other check, because nothing else re-runs an ingest and looks. A committed
    ``demo/report.md`` that no longer matches what the code renders means the artifact a
    stranger reads is describing an older repo - and the in-process byte-identical test
    only compares two renders in the same run, so it cannot see either.

    Skips with a warning when the GEDCOM is not cached: the file is fetched at build time,
    never vendored, so a fresh clone without a ``mise run demo`` has nothing to ingest. The
    demo target runs this path anyway.
    """
    gedcom = ROOT / ".cache" / "demo" / "waugh.ged"
    if not gedcom.exists():
        WARNINGS.append(
            "idempotency/reproducibility check skipped: .cache/demo/waugh.ged is not fetched "
            "(run `mise run demo` once to create it)"
        )
        return

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "check.duckdb"
        for args in (
            ("init", "--database", str(db_path)),
            (
                "ingest",
                "--gedcom",
                str(gedcom),
                "--source-id",
                "waugh-ged",
                "--database",
                str(db_path),
            ),
        ):
            code, out = _genealogy(*args)
            if code != 0:
                raise Failure(f"`genealogy {args[0]}` failed while rebuilding the demo:\n{out}")

        first_counts, first_people = _table_counts(db_path)
        code, out = _genealogy(
            "ingest",
            "--gedcom",
            str(gedcom),
            "--source-id",
            "waugh-ged",
            "--database",
            str(db_path),
        )
        if code != 0:
            raise Failure(f"the second `genealogy ingest` failed:\n{out}")
        second_counts, second_people = _table_counts(db_path)
        if first_counts != second_counts or first_people != second_people:
            raise Failure(
                "ingesting the same GEDCOM twice changed the database, so ingest is not "
                f"idempotent.\n  first:  {first_counts}\n  second: {second_counts}\n"
                "A re-run must be a no-op; check the primary keys in schema.PRIMARY_KEYS "
                "and the ON CONFLICT clause in ingest.insert()"
            )

        person_id = _demo_subject_id(db_path)
        rendered: dict[str, Path] = {}
        for suffix, extra in (("md", ()), ("html", ("--format", "html"))):
            out_path = Path(tmp) / f"report.{suffix}"
            code, out = _genealogy(
                "report", person_id, *extra, "--database", str(db_path), "--out", str(out_path)
            )
            if code != 0:
                raise Failure(f"`genealogy report --format {suffix}` failed:\n{out}")
            rendered[suffix] = out_path

        for suffix in ("md", "html"):
            committed = ROOT / "demo" / f"report.{suffix}"
            if not committed.exists():
                raise Failure(
                    f"demo/report.{suffix} is missing. Run `mise run demo` and commit the artifact "
                    "the README points readers at"
                )
            if committed.read_bytes() != rendered[suffix].read_bytes():
                raise Failure(
                    f"demo/report.{suffix} does not match a fresh render, so the committed "
                    "artifact describes an older repo. Run `mise run demo` and commit the result in "
                    "the same commit as the change that altered it"
                )


def check_report_render_budget() -> None:
    """One demo report render stays inside the stated ceiling.

    A ceiling only earns its place if it is measured on the real artifact, so this renders
    the demo report from a rebuilt database and times it. The 50-URL probe is not timed
    here: it needs the network and 50 requests, which a pre-push gate cannot afford.
    """
    gedcom = ROOT / ".cache" / "demo" / "waugh.ged"
    if not gedcom.exists():
        WARNINGS.append(
            "performance budget skipped: .cache/demo/waugh.ged is not fetched (run `mise run demo`)"
        )
        return

    import tempfile
    import time

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "budget.duckdb"
        _genealogy("init", "--database", str(db_path))
        code, out = _genealogy(
            "ingest",
            "--gedcom",
            str(gedcom),
            "--source-id",
            "waugh-ged",
            "--database",
            str(db_path),
        )
        if code != 0:
            raise Failure(f"`genealogy ingest` failed while measuring the budget:\n{out}")
        person_id = _demo_subject_id(db_path)

        elapsed: dict[str, float] = {}
        for suffix, extra in (("md", ()), ("html", ("--format", "html"))):
            out_path = Path(tmp) / f"report.{suffix}"
            started = time.perf_counter()
            code, out = _genealogy(
                "report", person_id, *extra, "--database", str(db_path), "--out", str(out_path)
            )
            elapsed[suffix] = time.perf_counter() - started
            if code != 0:
                raise Failure(f"`genealogy report --format {suffix}` failed:\n{out}")

    slow = {
        suffix: seconds
        for suffix, seconds in elapsed.items()
        if seconds > REPORT_RENDER_BUDGET_SECONDS
    }
    if slow:
        detail = ", ".join(f"{suffix} {seconds:.2f}s" for suffix, seconds in slow.items())
        raise Failure(
            f"demo report render exceeded the {REPORT_RENDER_BUDGET_SECONDS:.1f}s ceiling: {detail}. "
            "Either the render regressed or the ceiling is wrong - find out which before raising "
            "REPORT_RENDER_BUDGET_SECONDS in scripts/checks/demo.py"
        )
