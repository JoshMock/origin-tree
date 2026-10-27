"""The demo pipeline: orchestration and invariants, not the download.

Tests here do not hit the network. They exercise the offline pipeline against
the in-repo fixture, assert the determinism claim, assert the citation
property the product rests on, and guard the Makefile's pinned URL and sha256
against silent drift.
"""

from __future__ import annotations

import re
from pathlib import Path

import duckdb
import pytest

from genealogy.ingest import ingest_file, insert
from genealogy.report import render_html, render_markdown
from genealogy.schema import ddl

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "sample.ged"
MAKEFILE = ROOT / "Makefile"
SOURCE = "demo-test"


@pytest.fixture()
def database(tmp_path):
    path = tmp_path / "demo.duckdb"
    conn = duckdb.connect(str(path))
    conn.execute(ddl())
    insert(conn, ingest_file(FIXTURE, SOURCE), SOURCE)
    conn.close()
    return path


def _first_person_id(path: Path) -> str:
    conn = duckdb.connect(str(path))
    try:
        row = conn.execute(
            "SELECT subject_id FROM assertion GROUP BY subject_id ORDER BY count(*) DESC, subject_id LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None, "no assertions in database"
    return row[0]


def _render_both(path: Path, person_id: str) -> tuple[str, str]:
    conn = duckdb.connect(str(path))
    try:
        md = render_markdown(conn, person_id)
        html = render_html(conn, person_id)
    finally:
        conn.close()
    assert md is not None, "markdown render returned None"
    assert html is not None, "html render returned None"
    return md, html


def test_pipeline_runs_offline_against_fixture(database):
    """The pipeline produces a report in both formats from the in-repo fixture."""
    person_id = _first_person_id(database)
    md, html = _render_both(database, person_id)
    assert "# " in md
    assert "<h1>" in html
    assert "Source:" in md
    assert "Source:" in html


def test_two_consecutive_renders_are_byte_identical(database):
    """The determinism claim: running the pipeline twice yields the same bytes."""
    person_id = _first_person_id(database)
    first_md, first_html = _render_both(database, person_id)
    second_md, second_html = _render_both(database, person_id)
    assert first_md == second_md, "markdown output is not deterministic"
    assert first_html == second_html, "html output is not deterministic"


def test_every_timeline_line_carries_a_citation(database):
    """The property the product rests on: no claim without a source pointer."""
    person_id = _first_person_id(database)
    md, _ = _render_both(database, person_id)
    lines = md.splitlines()
    claim_indices = [
        i for i, line in enumerate(lines) if line.startswith("- **") and "Source:" not in line
    ]
    assert claim_indices, "no claims in the report"
    for i in claim_indices:
        assert i + 1 < len(lines), f"claim at line {i} has no source line under it"
        assert "Source:" in lines[i + 1], f"claim without citation: {lines[i]!r}"


def test_makefile_pins_the_demo_url_and_sha256():
    """A guard against someone silently swapping the dataset."""
    text = MAKEFILE.read_text(encoding="utf-8")
    expected_url = (
        "https://raw.githubusercontent.com/R-Computing-Lab/tidygedcom/"
        "refs/heads/main/inst/extdata/waugh.ged"
    )
    assert expected_url in text, "Makefile does not pin the demo URL"
    sha_match = re.search(r"DEMO_SHA256\s*:=\s*([0-9a-f]{64})", text)
    assert sha_match is not None, "Makefile does not pin a 64-character sha256"
    assert len(sha_match.group(1)) == 64, "sha256 is not 64 hex characters"


def test_demo_online_is_not_a_dependency_of_demo_test_or_check():
    """demo-online needs the network; it must not be pulled in by offline targets."""
    text = MAKEFILE.read_text(encoding="utf-8")
    # demo-online depends on demo, not the other way around.
    demo_line = next(line for line in text.splitlines() if re.match(r"^demo:", line))
    assert "demo-online" not in demo_line, "demo must not depend on demo-online"
    # test and check must not depend on demo-online either.
    for target in ("test", "check"):
        target_line = next(
            (line for line in text.splitlines() if re.match(rf"^{target}:", line)),
            None,
        )
        assert target_line is not None, f"Makefile has no {target} target"
        assert "demo-online" not in target_line, f"{target} must not depend on demo-online"


def test_makefile_pins_the_online_page_id_and_qids():
    """The pinned page id and the four place QIDs live in the Makefile, not in code."""
    text = MAKEFILE.read_text(encoding="utf-8")
    assert "sn83026170/1820-03-20" in text, "Makefile does not pin the online page id"
    for qid in ("Q351865", "Q88", "Q430328", "Q1025995"):
        assert qid in text, f"Makefile does not list {qid} in DEMO_ONLINE_QIDS"


def test_verify_demo_online_fails_when_pinned_page_missing(tmp_path):
    """The verify script fails loudly when the pinned page id is absent."""
    import subprocess

    report = tmp_path / "report.md"
    report.write_text("# Someone\n\nNo mentions here.\n", encoding="utf-8")
    script = ROOT / "scripts" / "verify_demo_online.py"
    proc = subprocess.run(
        ["uv", "run", "python", str(script), str(report)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0, "verify should fail when pinned page is missing"
    assert "sn83026170/1820-03-20" in proc.stderr


def test_verify_demo_online_passes_when_pinned_page_present(tmp_path):
    """The verify script passes when the pinned page id is present."""
    import subprocess

    report = tmp_path / "report.md"
    report.write_text(
        "# Someone\n\n## Newspaper mentions\n\n"
        "- **20 Mar 1820** - Alexandria gazette (sn83026170/1820-03-20)\n",
        encoding="utf-8",
    )
    script = ROOT / "scripts" / "verify_demo_online.py"
    proc = subprocess.run(
        ["uv", "run", "python", str(script), str(report)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"verify should pass: {proc.stderr}"
    assert "sn83026170/1820-03-20" in proc.stdout
