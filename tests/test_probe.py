"""Tests for the tier-2 fetchability probe.

The probe hits the network by default, so every test here monkeypatches the
fetch function. A test that hits the internet is a test that fails when the
network does.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from genealogy.probe import _classify, probe_sources, write_index


@pytest.fixture
def sources_dir(tmp_path: Path) -> Path:
    """Build a small sources tree with three manifests for the probe to read."""
    root = tmp_path / "sources"
    root.mkdir()

    # A source with two URLs, both alive.
    (root / "alive.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "alive_source",
                "title": "Alive Source",
                "licence": {"status": "open"},
                "acquisition": {
                    "urls": [
                        {"url": "https://example.com/a", "type": "api"},
                        {"url": "https://example.com/b", "type": "landing_page"},
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    # A source with one URL that is dead.
    (root / "dead.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "dead_source",
                "title": "Dead Source",
                "licence": {"status": "restricted"},
                "acquisition": {"urls": [{"url": "https://example.com/broken", "type": "api"}]},
            }
        ),
        encoding="utf-8",
    )

    # A source with no URLs at all.
    (root / "no-urls.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "no_urls_source",
                "title": "No URLs",
                "licence": {"status": "needs-check"},
                "acquisition": {},
            }
        ),
        encoding="utf-8",
    )
    return root


def _ok_fetch(
    url: str, timeout: int, gated: bool = False, query_endpoint: bool = False
) -> tuple[str, int | None, str | None]:
    return "ok", 200, None


def _fail_fetch(
    url: str, timeout: int, gated: bool = False, query_endpoint: bool = False
) -> tuple[str, int | None, str | None]:
    if "broken" in url:
        return "failed", None, "URLError: connection refused"
    return "ok", 200, None


def test_index_shape(sources_dir: Path):
    """The index has generated_at and a list of entries, each with the right keys."""
    index = probe_sources(sources_dir, fetch=_ok_fetch)
    assert "generated_at" in index
    assert isinstance(index["entries"], list)
    assert len(index["entries"]) == 3
    for entry in index["entries"]:
        assert "id" in entry
        assert "title" in entry
        assert "licence" in entry
        assert "status" in entry["licence"]
        assert "freshness" in entry
        assert "urls" in entry
        assert isinstance(entry["urls"], list)


def test_entries_sorted_by_id(sources_dir: Path):
    """The index is sorted by id so the file is diff-stable across runs."""
    index = probe_sources(sources_dir, fetch=_ok_fetch)
    ids = [e["id"] for e in index["entries"]]
    assert ids == sorted(ids)


def test_failed_url_demotes_freshness(sources_dir: Path):
    """A single failed URL drops the source's freshness to 'failed'."""
    index = probe_sources(sources_dir, fetch=_fail_fetch)
    by_id = {e["id"]: e for e in index["entries"]}
    assert by_id["alive_source"]["freshness"] == "ok"
    assert by_id["dead_source"]["freshness"] == "failed"
    # The dead URL's record carries the error.
    dead_urls = by_id["dead_source"]["urls"]
    assert len(dead_urls) == 1
    assert dead_urls[0]["status"] == "failed"
    assert dead_urls[0]["error"] is not None


def test_manifest_without_urls_yields_unknown(sources_dir: Path):
    """A source with no URLs gets freshness 'unknown', not a crash."""
    index = probe_sources(sources_dir, fetch=_ok_fetch)
    by_id = {e["id"]: e for e in index["entries"]}
    entry = by_id["no_urls_source"]
    assert entry["freshness"] == "unknown"
    assert entry["urls"] == []


def test_dry_run_makes_no_requests(sources_dir: Path):
    """Dry run lists what would be probed without calling the fetch function."""
    calls: list[str] = []

    def recording_fetch(
        url: str, timeout: int, gated: bool = False, query_endpoint: bool = False
    ) -> tuple[str, int | None, str | None]:
        calls.append(url)
        return "ok", 200, None

    index = probe_sources(sources_dir, fetch=recording_fetch, dry_run=True)
    assert calls == [], "dry run must not invoke the fetch function"
    # Every URL is pending; freshness is unknown because nothing was checked.
    for entry in index["entries"]:
        if entry["urls"]:
            assert entry["freshness"] == "unknown"
            for u in entry["urls"]:
                assert u["status"] == "pending"
                assert u["checked_at"] is None


def test_write_index_creates_parent_dirs(tmp_path: Path):
    """write_index creates the parent directory if it does not exist."""
    out = tmp_path / "catalog" / "index.json"
    write_index({"generated_at": "now", "entries": []}, out)
    assert out.exists()
    assert b'"generated_at"' in out.read_bytes()


def test_unparseable_manifest_recorded_as_unknown(tmp_path: Path):
    """A manifest that is not a mapping is recorded with freshness 'unknown'."""
    root = tmp_path / "sources"
    root.mkdir()
    # A YAML file that parses as a list, not a mapping.
    (root / "bad.yaml").write_text("- just\n- a\n- list\n", encoding="utf-8")
    index = probe_sources(root, fetch=_ok_fetch)
    assert len(index["entries"]) == 1
    entry = index["entries"][0]
    assert entry["freshness"] == "unknown"
    assert entry["error"] is not None


def test_gone_endpoint_is_a_failure_not_fresh():
    """404 and 410 are dead endpoints: they must demote, not read as fresh.

    The first cut of this probe treated any 4xx as 'reachable, therefore alive',
    which showed a 404 landing page as a fresh badge. That is the exact silent
    failure the probe exists to prevent, so the rule is pinned here.
    """
    assert _classify(404)[0] == "failed"
    assert _classify(410)[0] == "failed"
    assert _classify(500)[0] == "failed"
    assert _classify(503)[0] == "failed"


def test_access_controlled_endpoint_stays_live():
    """401/403/429 mean the host answered; the endpoint exists but is gated."""
    for code in (401, 403, 429):
        status, returned_code, error = _classify(code)
        assert status == "ok"
        assert returned_code == code
        assert error is not None, "an access-controlled verdict must say why"


def test_success_codes_are_live_and_silent():
    """2xx and 3xx are live, and carry no error text."""
    assert _classify(200) == ("ok", 200, None)
    assert _classify(302)[0] == "ok"


def test_urls_field_must_be_a_list(tmp_path: Path):
    """A manifest that declares urls as a string is refused, not probed character by character.

    A malformed urls field (string instead of list) would otherwise iterate over
    characters, probing 'h', 't', 't', 'p', ... as separate URLs. That is the
    exact kind of silent failure the probe exists to prevent. The manifest layer
    raises ValueError; the probe catches it and records an error with no URLs.
    """
    root = tmp_path / "sources"
    root.mkdir()
    (root / "bad-urls.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "bad_urls_source",
                "title": "Bad URLs",
                "licence": {"status": "open"},
                "acquisition": {"urls": "https://example.com/not-a-list"},
            }
        ),
        encoding="utf-8",
    )
    index = probe_sources(root, fetch=_ok_fetch)
    entry = index["entries"][0]
    assert entry["freshness"] == "unknown"
    assert entry["urls"] == []


def test_gated_400_is_not_a_dead_endpoint(tmp_path: Path):
    """A key-gated API that answers 400 to an anonymous request stays live.

    Europeana returns 400 (not 401) when the wskey is missing, so a plain
    "400 is dead" rule demoted a working source. The manifest declares
    auth: api_key, and that declaration is what makes the difference.
    """
    root = tmp_path / "sources"
    root.mkdir()
    (root / "gated.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "gated_source",
                "title": "Gated Source",
                "licence": {"status": "needs-check"},
                "acquisition": {
                    "urls": [{"url": "https://example.com/api", "type": "api"}],
                    "auth": "api_key",
                },
            }
        ),
        encoding="utf-8",
    )
    (root / "ungated.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "ungated_source",
                "title": "Ungated Source",
                "licence": {"status": "open"},
                "acquisition": {
                    "urls": [{"url": "https://example.com/api", "type": "query_endpoint"}],
                    "auth": "none",
                },
            }
        ),
        encoding="utf-8",
    )

    def four_hundred(url: str, timeout: int, gated: bool = False, query_endpoint: bool = False):
        return _classify(400, gated, query_endpoint)

    index = probe_sources(root, fetch=four_hundred)
    by_id = {e["id"]: e for e in index["entries"]}
    assert by_id["gated_source"]["freshness"] == "ok"
    # A query_endpoint that answers 400 is not dead and is not fresh either: the
    # probe learned nothing, so the source stays `unknown`. The guard the old
    # assertion protected is intact - a 400 still cannot buy an `ok` badge.
    assert by_id["ungated_source"]["freshness"] == "unknown"
    assert by_id["ungated_source"]["urls"][0]["status"] == "unchecked"


def test_gated_404_is_still_dead():
    """A declared key does not excuse a wrong path."""
    assert _classify(404, gated=True)[0] == "failed"
    assert _classify(410, gated=True)[0] == "failed"


def test_query_endpoint_400_is_unchecked_not_dead():
    """A bare 400 from a URL the manifest types `query_endpoint` is not a death certificate.

    Overpass answers 400 to the probe's bare request and 200 to a query, so a
    plain "400 is dead" rule reported a working source as `failed`. The type is
    the manifest's own declaration, which is what makes the difference - and the
    verdict cannot be `ok`, because nothing answered with records.
    """
    status, code, error = _classify(400, query_endpoint=True)
    assert status == "unchecked"
    assert code == 400
    assert error is not None, "an unchecked verdict must say why"


def test_400_from_an_api_url_demotes():
    """`api` promises a program gets records back, so a bare 400 means the type is wrong.

    The tolerance belongs to `query_endpoint` alone. A URL typed `api` that
    refuses the probe's bare request has the wrong word on it, and the summary
    saying so is the fix being pointed at.
    """
    assert _classify(400)[0] == "failed"
    assert _classify(400, gated=False, query_endpoint=False)[0] == "failed"


def test_a_gated_query_endpoint_is_still_unchecked():
    """The type is the more specific declaration, so it explains the 400 first.

    A manifest that declares both `query_endpoint` and an `auth` field is not
    entitled to `ok` on a bare 400: `gated` would call the host answered when
    nothing did. Under-claiming is the honest way to be wrong here.
    """
    assert _classify(400, gated=True, query_endpoint=True)[0] == "unchecked"


def test_a_query_endpoint_404_is_still_dead():
    """A declared type does not excuse a wrong path, for gated or for query endpoints."""
    assert _classify(404, query_endpoint=True)[0] == "failed"
    assert _classify(410, query_endpoint=True)[0] == "failed"
    assert _classify(500, query_endpoint=True)[0] == "failed"


def test_one_unchecked_url_leaves_the_source_unknown(tmp_path: Path):
    """A source with a live landing page and an unqueryable endpoint is `unknown`.

    Not `ok` (nothing proved the endpoint works) and not `failed` (nothing showed
    it dead): the honest answer is that the probe could not test it.
    """
    root = tmp_path / "sources"
    root.mkdir()
    (root / "query-api.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "query_api_source",
                "title": "Query API Source",
                "licence": {"status": "open"},
                "acquisition": {
                    "urls": [
                        {"url": "https://example.com/api/interpreter", "type": "query_endpoint"},
                        {"url": "https://example.com/", "type": "landing_page"},
                    ],
                    "auth": "none",
                },
            }
        ),
        encoding="utf-8",
    )

    def query_says_400(url: str, timeout: int, gated: bool = False, query_endpoint: bool = False):
        if query_endpoint:
            return _classify(400, gated, query_endpoint)
        return "ok", 200, None

    index = probe_sources(root, fetch=query_says_400)
    entry = index["entries"][0]
    assert entry["freshness"] == "unknown"
    by_url = {u["url"]: u["status"] for u in entry["urls"]}
    assert by_url == {
        "https://example.com/api/interpreter": "unchecked",
        "https://example.com/": "ok",
    }


def test_a_failure_outranks_an_unchecked_url(tmp_path: Path):
    """One dead URL still demotes the source, even beside an untestable one."""
    root = tmp_path / "sources"
    root.mkdir()
    (root / "mixed.yaml").write_text(
        yaml.safe_dump(
            {
                "id": "mixed_source",
                "title": "Mixed Source",
                "licence": {"status": "open"},
                "acquisition": {
                    "urls": [
                        {"url": "https://example.com/api", "type": "query_endpoint"},
                        {"url": "https://example.com/gone", "type": "download"},
                    ],
                    "auth": "none",
                },
            }
        ),
        encoding="utf-8",
    )

    def mixed(url: str, timeout: int, gated: bool = False, query_endpoint: bool = False):
        if "gone" in url:
            return _classify(404, gated, query_endpoint)
        return _classify(400, gated, query_endpoint)

    index = probe_sources(root, fetch=mixed)
    assert index["entries"][0]["freshness"] == "failed"
