"""The review gate over name leads.

A name match in a generic source's search index is not a citation. It is written
as a ``name_lead`` assertion, rendered in its own report section, and promoted to
a mention only when a human reads the artifact. These tests pin that boundary,
because the failure mode is silent: a lead that renders like evidence reads as
proof that a person was found in a source.
"""

from __future__ import annotations

import duckdb

from genealogy.cli import leads as leads_cmd
from genealogy.cli import review_lead
from genealogy.ingest import IngestResult, _assertion, insert
from genealogy.report import render_html, render_markdown
from genealogy.schema import ddl

LEAD_TITLE = "A book whose text contains the name"


def _seed(conn: duckdb.DuckDBPyConnection) -> None:
    """One person, one generic-source hit, written as a lead."""
    result = IngestResult(
        people=[
            {
                "person_id": "p1",
                "canonical_name": "William Waugh",
                "sex": "M",
                "birth_date": "1775",
                "death_date": "1852",
            }
        ],
        records=[
            {
                "record_id": "rec1",
                "source_id": "wikipedia",
                "record_kind": "encyclopedia_article",
                "record_url": "http://example.test/a",
                "title": LEAD_TITLE,
                "record_date": "2026-01-01",
                "snippet": "William Waugh was a planter.",
                "image_url": None,
                "record_key": "1",
            }
        ],
        assertions=[
            _assertion("p1", "name_lead", "rec1", "wikipedia", "1", "generic_search_match"),
        ],
    )
    insert(conn, result, "wikipedia")


def _db(tmp_path):
    path = tmp_path / "leads.duckdb"
    conn = duckdb.connect(str(path))
    conn.execute(ddl())
    _seed(conn)
    conn.close()
    return path


def test_lead_renders_in_its_own_section_not_as_a_mention(tmp_path):
    """A lead appears under its own heading and never under a mentions heading."""
    path = _db(tmp_path)
    conn = duckdb.connect(str(path))
    try:
        md = render_markdown(conn, "p1")
    finally:
        conn.close()
    assert md is not None
    assert "## Leads awaiting review" in md
    assert "Leads awaiting review" in md
    # The lead's artifact is named, so a reviewer knows what to open.
    assert LEAD_TITLE in md
    # And it is not rendered as a mention: no mention heading carries it.
    assert "## Mentions" not in md
    assert "## Encyclopedia" not in md


def test_lead_section_says_it_is_not_evidence(tmp_path):
    path = _db(tmp_path)
    conn = duckdb.connect(str(path))
    try:
        md = render_markdown(conn, "p1")
    finally:
        conn.close()
    assert md is not None
    assert "Nothing here is counted as a citation" in md
    assert "genealogy accept-lead" in md


def test_html_renders_the_lead_section(tmp_path):
    path = _db(tmp_path)
    conn = duckdb.connect(str(path))
    try:
        page = render_html(conn, "p1")
    finally:
        conn.close()
    assert page is not None
    assert "<h2>Leads awaiting review</h2>" in page


def test_leads_command_lists_the_lead_with_a_promote_hint(tmp_path, capsys):
    path = _db(tmp_path)
    rc = leads_cmd(None, None, path)
    out = capsys.readouterr().out
    assert rc == 0
    assert LEAD_TITLE in out
    assert "accept-lead" in out
    assert "1 lead(s) awaiting review" in out
    assert "None of them are counted as citations" in out


def test_leads_command_scopes_by_source(tmp_path, capsys):
    path = _db(tmp_path)
    rc = leads_cmd(None, "openlibrary", path)
    out = capsys.readouterr().out
    assert rc == 0
    # A source with no leads must not claim to have any.
    assert "no unreviewed leads" in out
    assert LEAD_TITLE not in out


def test_accepting_a_lead_promotes_it_to_a_mention(tmp_path, capsys):
    """The gate: acceptance is the only thing that turns a lead into a citation."""
    path = _db(tmp_path)
    rc = review_lead("p1", "rec1", "wikipedia", "accept", path)
    capsys.readouterr()
    assert rc == 0
    conn = duckdb.connect(str(path))
    try:
        predicate = conn.execute(
            "SELECT predicate FROM assertion WHERE subject_id = 'p1' AND object_id = 'rec1'"
        ).fetchone()[0]
        md = render_markdown(conn, "p1")
    finally:
        conn.close()
    assert predicate == "mentioned_in"
    assert md is not None
    assert "## Leads awaiting review" not in md
    assert LEAD_TITLE in md


def test_rejecting_a_lead_records_the_judgement_and_keeps_the_record(tmp_path, capsys):
    """A rejection is durable and silent: the row stays, nothing renders it.

    Deleting the row was the first design and it was wrong. The search engine
    recomputes ``assertion_id`` from the same parts on every run and inserts with
    ``ON CONFLICT DO NOTHING``, so a deleted claim came straight back and asked a
    human to judge a record they had already judged. The row has to survive for
    the rejection to mean anything.
    """
    path = _db(tmp_path)
    rc = review_lead("p1", "rec1", "wikipedia", "reject", path)
    capsys.readouterr()
    assert rc == 0
    conn = duckdb.connect(str(path))
    try:
        predicate = conn.execute(
            "SELECT predicate FROM assertion WHERE subject_id = 'p1' AND object_id = 'rec1'"
        ).fetchone()[0]
        records = conn.execute("SELECT count(*) FROM record WHERE record_id = 'rec1'").fetchone()[0]
        md = render_markdown(conn, "p1")
    finally:
        conn.close()
    assert predicate == "name_lead_rejected"
    assert records == 1
    assert md is not None
    # The artifact must not render anywhere: not as a lead, not as a claim.
    assert LEAD_TITLE not in md
    assert "Leads awaiting review" not in md


def test_a_rejected_lead_is_not_listed_again(tmp_path, capsys):
    path = _db(tmp_path)
    review_lead("p1", "rec1", "wikipedia", "reject", path)
    capsys.readouterr()
    rc = leads_cmd(None, None, path)
    out = capsys.readouterr().out
    assert rc == 0
    assert "no unreviewed leads" in out
    assert LEAD_TITLE not in out


def test_a_rejected_lead_does_not_come_back_when_the_writer_runs_again(tmp_path, capsys):
    """The point of keeping the row: the writer's next run collides with it.

    Re-running the source is the normal case, not an edge case, so a rejection
    that a re-run undoes would be worthless.
    """
    path = _db(tmp_path)
    review_lead("p1", "rec1", "wikipedia", "reject", path)
    capsys.readouterr()
    conn = duckdb.connect(str(path))
    try:
        _seed(conn)  # the same hit the engine would write again
        predicates = [
            row[0]
            for row in conn.execute(
                "SELECT predicate FROM assertion WHERE subject_id = 'p1' ORDER BY predicate"
            ).fetchall()
        ]
    finally:
        conn.close()
    assert predicates == ["name_lead_rejected"]


def test_reviewing_keeps_the_assertion_id_so_a_rerun_collides(tmp_path, capsys):
    """``assertion_id`` identifies the claim as written, and a review preserves it.

    Recomputing the id from the new predicate would be the tidier-looking choice
    and it reopens the same hole: the engine would write the original lead back.
    """
    path = _db(tmp_path)
    conn = duckdb.connect(str(path))
    try:
        before = conn.execute(
            "SELECT assertion_id FROM assertion WHERE object_id = 'rec1'"
        ).fetchone()[0]
    finally:
        conn.close()
    review_lead("p1", "rec1", "wikipedia", "accept", path)
    capsys.readouterr()
    conn = duckdb.connect(str(path))
    try:
        after = conn.execute(
            "SELECT assertion_id FROM assertion WHERE object_id = 'rec1'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert after == before


def test_the_record_row_survives_both_decisions(tmp_path, capsys):
    for decision in ("accept", "reject"):
        case = tmp_path / decision
        case.mkdir(exist_ok=True)
        path = _db(case)
        review_lead("p1", "rec1", "wikipedia", decision, path)
        capsys.readouterr()
        conn = duckdb.connect(str(path))
        try:
            records = conn.execute(
                "SELECT count(*) FROM record WHERE record_id = 'rec1'"
            ).fetchone()[0]
        finally:
            conn.close()
        assert records == 1, decision


def test_purpose_built_adapters_keep_the_evidence_predicate():
    """Only the generic engine defaults to a lead; adapters that read records do not.

    Chronicling America verifies word coordinates and FreeBMD reads registration
    index entries, so both assert ``mentioned_in``. If this ever flips, the
    catalog starts calling name matches evidence.
    """
    from pathlib import Path

    import yaml

    for manifest, expected in (
        ("sources/chronicling-america.yaml", "mentioned_in"),
        ("sources/uk/vital-records/freebmd.yaml", "mentioned_in"),
    ):
        data = yaml.safe_load(Path(manifest).read_text(encoding="utf-8"))
        declared = (data.get("schema") or {}).get("mention_predicate", "mentioned_in")
        assert declared == expected, f"{manifest} declares {declared}"


def test_generic_manifests_declare_a_lead_explicitly():
    """Every manifest the generic engine serves says so in the file, not by default.

    The engine's default is already the weak claim, but a reader of a manifest
    should not have to know the default to know what the source asserts.
    """
    from pathlib import Path

    import yaml

    root = Path("sources")
    checked = 0
    for path in sorted(root.rglob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("search"):
            continue
        checked += 1
        declared = (data.get("schema") or {}).get("mention_predicate")
        assert declared, f"{path} has a search block but declares no mention_predicate"
        assert declared in ("name_lead", "mentioned_in"), f"{path} declares {declared}"
    assert checked >= 7
