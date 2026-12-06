"""Tests for the local source browser.

The browser's job is to show what the manifests say and where a person is needed. These
tests pin that it reads the catalog without inventing anything, that the map comes from
coverage rather than from the directory alone, that the work list names the fix and links
the issue, and that a preview writes nothing and uses the manifest's own endpoint.
"""

from __future__ import annotations

import json
from pathlib import Path

from genealogy import browse


def _manifest(
    source_id: str,
    *,
    title: str | None = None,
    provider: str = "An Archive",
    places: str = "United States",
    licence: str = "open",
    method: str = "api",
    urls: list[tuple[str, str]] | None = None,
    search: bool = False,
    search_url: str | None = "https://example.test/search",
) -> str:
    """A minimal but valid manifest, in the shape the catalog actually uses.

    ``search_url=None`` writes FreeBMD's shape: a search block for a form, with no URL the
    generic engine can query. ``urls=[]`` writes a declared empty URL list.
    """
    if urls is None:
        urls = [("https://example.test/api", "api")]
    lines = [
        f"id: {source_id}",
        f"title: {title or source_id}",
        "kind: source",
        f"provider: {provider}",
        "acquisition:",
        f"  method: {method}",
    ]
    if urls:
        lines.append("  urls:")
        lines += [f"    - url: {url}\n      type: {kind}" for url, kind in urls]
    else:
        lines.append("  urls: []")
    lines += [
        "  auth: none",
        "coverage:",
        "  dates: 1800-1900",
        f"  places: {places}",
        "  entities: [birth, death]",
        "licence:",
        f"  status: {licence}",
        "schema:",
        "  entity:",
        "    - {name: record_id, type: string}",
        "    - {name: name, type: string}",
        "joins: []",
        "provenance:",
        "  required: true",
        "  record_pointer: the record id",
    ]
    if search:
        lines += ["search:"]
        lines += (
            [f"  url: {search_url}"] if search_url else ["  form_url: https://example.test/form"]
        )
        lines += [
            "  params:",
            "    q: '{name}'",
            "  results_path: results",
            "  fields:",
            "    record_key: id",
            "    title: title",
        ]
    return "\n".join(lines) + "\n"


def _write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _catalog(root: Path) -> list[browse.Source]:
    return browse.load_sources(root)


def test_load_sources_reads_the_fields_a_browser_groups_on(tmp_path: Path) -> None:
    _write(tmp_path, "us/archives/foo.yaml", _manifest("foo", places="Vermont, United States"))
    sources = _catalog(tmp_path)
    assert len(sources) == 1
    source = sources[0]
    assert source.id == "foo"
    assert source.country == "us"
    assert source.title == "foo"
    assert source.licence == "open"
    assert source.entities == ("birth", "death")
    assert source.urls == ({"url": "https://example.test/api", "type": "api"},)
    assert source.error is None


def test_load_sources_records_an_unparseable_manifest_rather_than_raising(tmp_path: Path) -> None:
    _write(tmp_path, "us/broken.yaml", "id: [unclosed\n")
    source = _catalog(tmp_path)[0]
    assert source.error is not None
    assert source.id == "broken"


def test_load_sources_uses_the_adapter_map_it_is_given(tmp_path: Path) -> None:
    path = _write(tmp_path, "us/foo.yaml", _manifest("foo"))
    sources = browse.load_sources(tmp_path, adapter_map={str(path.resolve()): "foo_adapter"})
    assert sources[0].adapter == "foo_adapter"


def test_coverage_prefers_a_named_us_state_over_the_whole_country(tmp_path: Path) -> None:
    _write(tmp_path, "us/foo.yaml", _manifest("foo", places="California, United States"))
    points, worldwide, unmapped = browse.coverage_points(_catalog(tmp_path))
    keys = {point.key for point in points}
    assert keys == {"us:California"}
    assert worldwide == []
    assert unmapped == []


def test_coverage_reads_every_country_named_in_the_coverage(tmp_path: Path) -> None:
    _write(tmp_path, "de/foo.yaml", _manifest("foo", places="Germany and Austria"))
    points, _, _ = browse.coverage_points(_catalog(tmp_path))
    assert {point.key for point in points} == {"de", "at"}


def test_coverage_keeps_a_worldwide_source_off_the_map(tmp_path: Path) -> None:
    _write(tmp_path, "global/foo.yaml", _manifest("foo", places="worldwide"))
    points, worldwide, unmapped = browse.coverage_points(_catalog(tmp_path))
    assert points == []
    assert [source.id for source in worldwide] == ["foo"]
    assert unmapped == []


def test_coverage_keeps_an_unmapped_source_off_both_lists(tmp_path: Path) -> None:
    """A source that names no known place never claimed worldwide coverage, so it is neither."""
    _write(tmp_path, "global/foo.yaml", _manifest("foo", places="Mediterranean, Near East"))
    points, worldwide, unmapped = browse.coverage_points(_catalog(tmp_path))
    assert points == []
    assert worldwide == []
    assert [source.id for source in unmapped] == ["foo"]
    assert "Mediterranean, Near East" in browse.render_map(_catalog(tmp_path))


def test_coverage_pins_the_places_a_worldwide_source_names(tmp_path: Path) -> None:
    """ "worldwide, strongest in the United States" still names a place worth a marker."""
    _write(
        tmp_path,
        "global/foo.yaml",
        _manifest("foo", places="worldwide (strongest United States)"),
    )
    points, worldwide, _ = browse.coverage_points(_catalog(tmp_path))
    assert {point.key for point in points} == {"us"}
    assert worldwide == []


def test_a_national_source_with_international_records_stays_home(tmp_path: Path) -> None:
    """ "some international records" qualifies a national source; it does not relocate it."""
    _write(
        tmp_path,
        "us/foo.yaml",
        _manifest("foo", places="United States (with some international military records)"),
    )
    points, worldwide, _ = browse.coverage_points(_catalog(tmp_path))
    assert {point.key for point in points} == {"us"}
    assert worldwide == []


def test_attention_names_the_licence_fix_and_links_an_issue(tmp_path: Path) -> None:
    path = _write(tmp_path, "us/foo.yaml", _manifest("foo", licence="needs-check"))
    sources = browse.load_sources(tmp_path, adapter_map={str(path.resolve()): "foo_adapter"})
    problems = browse.attention(sources, repo="https://example.test/repo")
    assert [problem.kind for problem in problems] == ["licence"]
    assert problems[0].issue_url is not None
    assert "issues/new" in problems[0].issue_url


def test_attention_reports_a_method_with_no_reader(tmp_path: Path) -> None:
    _write(tmp_path, "us/foo.yaml", _manifest("foo"))
    problems = browse.attention(_catalog(tmp_path))
    assert [problem.kind for problem in problems] == ["adapter"]

    _write(tmp_path, "us/bar.yaml", _manifest("bar", search=True))
    problems = browse.attention(_catalog(tmp_path))
    assert [problem.kind for problem in problems] == ["adapter"]  # bar is served; foo is not


def test_attention_reports_a_failed_probe(tmp_path: Path) -> None:
    _write(tmp_path, "us/foo.yaml", _manifest("foo", licence="open"))
    problems = browse.attention(_catalog(tmp_path), probe={"foo": {"freshness": "failed"}})
    assert any(problem.kind == "probe" for problem in problems)


def test_repo_url_reads_project_metadata(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "x"\n\n[project.urls]\nRepository = "https://example.test/x"\n',
    )
    assert browse.repo_url(tmp_path) == "https://example.test/x"
    assert browse.repo_url(tmp_path / "nowhere") is None


def test_index_lists_sources_and_filters_by_text(tmp_path: Path) -> None:
    _write(tmp_path, "us/alpha.yaml", _manifest("alpha", title="Alpha Records"))
    _write(tmp_path, "us/beta.yaml", _manifest("beta", title="Beta Records"))
    sources = _catalog(tmp_path)

    everything = browse.render_index(sources, [])
    assert "Alpha Records" in everything and "Beta Records" in everything

    filtered = browse.render_index(sources, [], q="alpha")
    assert "Alpha Records" in filtered and "Beta Records" not in filtered


def test_source_page_shows_the_declared_table_and_the_manifest(tmp_path: Path) -> None:
    _write(tmp_path, "us/foo.yaml", _manifest("foo"))
    page = browse.render_source(_catalog(tmp_path)[0])
    assert "record_id" in page
    assert "Declared table" in page
    assert "Show the full manifest" in page


def test_map_names_its_points(tmp_path: Path) -> None:
    _write(tmp_path, "au/foo.yaml", _manifest("foo", places="Australia"))
    page = browse.render_map(_catalog(tmp_path))
    assert "Australia" in page
    assert "<svg" in page


def test_problems_page_renders_an_issue_button(tmp_path: Path) -> None:
    _write(tmp_path, "us/foo.yaml", _manifest("foo", licence="needs-check"))
    sources = _catalog(tmp_path)
    problems = browse.attention(sources, repo="https://example.test/repo")
    page = browse.render_problems(problems, repo="https://example.test/repo")
    assert "Open issue" in page
    assert "https://example.test/repo/issues/new" in page


def test_route_serves_each_page_and_404s_unknown(tmp_path: Path) -> None:
    _write(tmp_path, "us/foo.yaml", _manifest("foo"))
    sources = _catalog(tmp_path)
    problems = browse.attention(sources)

    for path in ("/", "/map", "/problems", "/source/foo"):
        status, content_type, body = browse.route(
            path, {}, sources, problems=problems, repo="https://example.test/repo"
        )
        assert status == 200, path
        assert content_type.startswith("text/html")
        assert body.startswith("<!doctype html>")

    status, _, _ = browse.route("/source/missing", {}, sources, problems=problems)
    assert status == 404


def test_route_preview_uses_the_injected_fetch(tmp_path: Path) -> None:
    _write(tmp_path, "us/foo.yaml", _manifest("foo", search=True))
    sources = _catalog(tmp_path)

    def fake_fetch(url: str, headers: dict, timeout: int, retries: int) -> str:
        return json.dumps({"results": [{"id": "r1", "title": "A Hit"}]})

    status, _, body = browse.route(
        "/source/foo/preview", {"q": ["example"]}, sources, fetch=fake_fetch
    )
    assert status == 200
    assert "A Hit" in body


def test_preview_without_a_query_fetches_nothing(tmp_path: Path) -> None:
    _write(tmp_path, "us/foo.yaml", _manifest("foo", search=True))
    source = _catalog(tmp_path)[0]

    def should_not_be_called(*_args, **_kwargs):
        raise AssertionError("no fetch for an empty query")

    _, _, body = browse.render_preview(source, "", fetch=should_not_be_called)
    assert "nothing was fetched" in body


def test_preview_reports_a_failed_fetch_instead_of_raising(tmp_path: Path) -> None:
    """A dead endpoint is a page a person can read, not a traceback in the server."""
    _write(tmp_path, "us/foo.yaml", _manifest("foo", search=True))
    source = _catalog(tmp_path)[0]

    def dead_endpoint(*_args, **_kwargs):
        raise OSError("connection refused")

    status, _, body = browse.render_preview(source, "example", fetch=dead_endpoint)
    assert status == 200
    assert "could not fetch" in body
    assert "connection refused" in body


def test_preview_links_only_an_http_record_url(tmp_path: Path) -> None:
    """The record URL comes from the source's response, so a non-http one is not a link."""
    _write(tmp_path, "us/foo.yaml", _manifest("foo", search=True))
    source = _catalog(tmp_path)[0]

    def fake_fetch(url, headers, timeout, retries):
        return json.dumps(
            {"results": [{"id": "r1", "title": "A Hit", "url": "javascript:alert(1)"}]}
        )

    _, _, body = browse.render_preview(source, "example", fetch=fake_fetch)
    assert "A Hit" in body
    assert 'href="javascript:alert(1)"' not in body


def test_source_page_shows_the_manifest_file_itself(tmp_path: Path) -> None:
    """The page shows the manifest's own words, comments included - not a re-dump of them."""
    _write(
        tmp_path,
        "us/foo.yaml",
        "# Access choice: keyless API, verified 2026-01-01.\n" + _manifest("foo"),
    )
    page = browse.render_source(_catalog(tmp_path)[0])
    assert "Access choice: keyless API, verified 2026-01-01" in page


def test_source_page_shows_a_manifest_that_did_not_parse(tmp_path: Path) -> None:
    """A broken manifest is the one a person most needs to read, so it is still shown."""
    _write(tmp_path, "us/broken.yaml", "id: [unclosed\n")
    page = browse.render_source(_catalog(tmp_path)[0])
    assert "id: [unclosed" in page
    assert "ParserError" in page


def test_attention_reports_a_source_with_no_endpoint(tmp_path: Path) -> None:
    _write(tmp_path, "us/foo.yaml", _manifest("foo", urls=[], search=True))
    problems = browse.attention(_catalog(tmp_path))
    assert [problem.kind for problem in problems] == ["endpoint"]


def test_a_form_only_search_block_is_not_counted_as_readable(tmp_path: Path) -> None:
    """FreeBMD's shape: a search block with no url is an adapter's job, not the engine's."""
    _write(
        tmp_path,
        "uk/foo.yaml",
        _manifest("foo", method="scrape", search=True, search_url=None),
    )
    sources = _catalog(tmp_path)
    problems = browse.attention(sources)
    assert [problem.kind for problem in problems] == ["adapter"]
    assert "needs-adapter" in browse.render_index(sources, problems)


def test_coverage_reads_a_us_abbreviation_with_dots(tmp_path: Path) -> None:
    """``U.S.`` ends in a dot, where a trailing word boundary never matches - this maps it."""
    _write(tmp_path, "global/foo.yaml", _manifest("foo", places="records from the U.S."))
    points, worldwide, unmapped = browse.coverage_points(_catalog(tmp_path))
    assert {point.key for point in points} == {"us"}
    assert worldwide == []
    assert unmapped == []
