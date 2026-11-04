"""Tests for the adapter backlog ranking.

The ranking is a judgement, so what these tests pin is not its wisdom but its honesty:
that only what the repo can measure is measured, that a manifest already served by an
adapter or the search engine can never appear, that a gated or unprobed endpoint is never
reported as dead or as ready, and that two runs over the same inputs agree.
"""

from __future__ import annotations

import json
from pathlib import Path

from genealogy.backlog import (
    TIERS,
    _probe_verdict,
    adapter_coverage,
    build,
    render,
)

ADAPTER_MODULE = '''
"""An adapter that names its manifest path, the way every adapter in the repo does."""

MANIFEST = Path("sources/us/land/blm-general-land-office.yaml")
'''


def _manifest(
    source_id: str,
    *,
    search: bool = False,
    licence: str = "open",
    auth: str = "none",
    method: str = "api",
    urls: list[str] | None = None,
) -> str:
    """A minimal manifest, plus a search block when one is asked for."""
    lines = [
        f"id: {source_id}",
        f"name: {source_id}",
        "acquisition:",
        f"  method: {method}",
    ]
    if urls is not None:
        lines.append("  urls:")
        lines.extend(f"    - {url}" for url in urls)
    lines.extend(
        [
            f"  auth: {auth}",
            "  size_estimate: a claim, not a measurement",
            "  refresh: continuous",
            "licence:",
            f"  status: {licence}",
        ]
    )
    if search:
        lines.extend(["search:", "  endpoint: declared-elsewhere", "  response_path: results"])
    return "\n".join(lines) + "\n"


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    """A tmp repo with a module dir and a manifest root, laid out like the real one."""
    src = tmp_path / "src" / "genealogy"
    src.mkdir(parents=True)
    (src / "blm.py").write_text(ADAPTER_MODULE, encoding="utf-8")
    manifests = tmp_path / "sources"
    (manifests / "us" / "land").mkdir(parents=True)
    (manifests / "us" / "land" / "blm-general-land-office.yaml").write_text(
        _manifest("blm_general_land_office"), encoding="utf-8"
    )
    return manifests, src


def _probe_index(tmp_path: Path, entries: list[dict]) -> Path:
    path = tmp_path / "catalog" / "index.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"entries": entries}), encoding="utf-8")
    return path


def _ok(source_id: str, code: int = 200) -> dict:
    return {
        "id": source_id,
        "freshness": "ok",
        "urls": [{"url": "declared-url", "status": "ok", "http_status": code, "error": None}],
    }


def test_adapter_module_naming_its_manifest_is_coverage(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    coverage = adapter_coverage(manifests, src)
    assert list(coverage.values()) == ["blm"]


def test_cli_default_path_does_not_claim_an_adapter_manifest(tmp_path: Path) -> None:
    """The CLI carries manifest paths as argparse defaults; it does not ingest them.

    ``cli.py`` sorts last, so without a precedence rule it overwrote the real adapter's
    claim and ``genealogy backlog`` credited the command surface for the adapter's work.
    """
    manifests, src = _repo(tmp_path)
    manifest = manifests / "us" / "land" / "blm-general-land-office.yaml"
    (src / "cli.py").write_text(
        "import argparse\nfrom pathlib import Path\n\n"
        "p = argparse.ArgumentParser()\n"
        'p.add_argument("--manifest", type=Path, default=Path("sources/us/land/blm-general-land-office.yaml"))\n',
        encoding="utf-8",
    )
    coverage = adapter_coverage(manifests, src)
    assert coverage[str(manifest.resolve())] == "blm"


def test_manifest_named_only_in_the_cli_keeps_its_coverage(tmp_path: Path) -> None:
    """The CLI fills the gap when no adapter names the path, so counts do not move.

    The defect is misattribution, not coverage: a manifest the CLI alone mentions would
    silently become a backlog candidate if the CLI's claim were dropped outright.
    """
    manifests, src = _repo(tmp_path)
    manifest = manifests / "us" / "land" / "blm-general-land-office.yaml"
    (src / "blm.py").unlink()
    (src / "cli.py").write_text(
        "import argparse\nfrom pathlib import Path\n\n"
        "p = argparse.ArgumentParser()\n"
        'p.add_argument("--manifest", type=Path, default=Path("sources/us/land/blm-general-land-office.yaml"))\n',
        encoding="utf-8",
    )
    assert adapter_coverage(manifests, src) == {str(manifest.resolve()): "cli"}


def test_a_manifest_served_by_a_named_adapter_never_appears(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "extra.yaml").write_text(_manifest("extra"), encoding="utf-8")
    rows, counts = build(manifests, src, _probe_index(tmp_path, [_ok("extra")]))
    assert [row.source_id for row in rows] == ["extra"]
    assert counts["adapter"] == 1
    assert counts["total"] == 2


def test_a_manifest_with_a_search_block_never_appears(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "searched.yaml").write_text(
        _manifest("searched", search=True), encoding="utf-8"
    )
    rows, counts = build(manifests, src, _probe_index(tmp_path, [_ok("searched")]))
    assert rows == []
    assert counts["generic_search"] == 1


def test_keyless_open_and_answering_ranks_top(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "ready.yaml").write_text(_manifest("ready"), encoding="utf-8")
    rows, _ = build(manifests, src, _probe_index(tmp_path, [_ok("ready")]))
    assert [row.tier for row in rows] == ["answers-keyless-open"]


def test_a_licence_that_declares_restricted_is_blocked_even_when_the_endpoint_answers(
    tmp_path: Path,
) -> None:
    """A permanent licence block outranks a transient network fact."""
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "gated.yaml").write_text(
        _manifest("gated_licence", licence="restricted"), encoding="utf-8"
    )
    rows, _ = build(manifests, src, _probe_index(tmp_path, [_ok("gated_licence")]))
    assert rows[0].tier == "blocked-licence"


def test_an_unreachable_restricted_source_is_still_reported_as_a_licence_block(
    tmp_path: Path,
) -> None:
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "gone.yaml").write_text(
        _manifest("gone", licence="restricted"), encoding="utf-8"
    )
    rows, _ = build(manifests, src, _probe_index(tmp_path, []))
    assert rows[0].tier == "blocked-licence"


def test_an_access_controlled_endpoint_is_gated_not_dead(tmp_path: Path) -> None:
    """The probe keeps a 403's status at ok and says access-controlled in `error`."""
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "portal.yaml").write_text(_manifest("portal"), encoding="utf-8")
    index = _probe_index(
        tmp_path,
        [
            {
                "id": "portal",
                "freshness": "ok",
                "urls": [
                    {
                        "url": "declared-url",
                        "status": "ok",
                        "http_status": 403,
                        "error": "HTTP 403 (access-controlled)",
                    }
                ],
            }
        ],
    )
    rows, _ = build(manifests, src, index)
    assert rows[0].tier == "reachable-gated"
    assert "gated" in rows[0].probe
    assert "does not answer" not in rows[0].probe


def test_a_declared_auth_value_gates_a_source_that_answers(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "keyed.yaml").write_text(
        _manifest("keyed", auth="api_key"), encoding="utf-8"
    )
    rows, _ = build(manifests, src, _probe_index(tmp_path, [_ok("keyed")]))
    assert rows[0].tier == "reachable-gated"


def test_no_declared_url_is_nothing_to_check_rather_than_dead(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "holding.yaml").write_text(_manifest("holding"), encoding="utf-8")
    index = _probe_index(
        tmp_path,
        [{"id": "holding", "freshness": "unknown", "urls": [{"url": None, "status": "unknown"}]}],
    )
    rows, _ = build(manifests, src, index)
    assert rows[0].tier == "blocked-endpoint"
    assert "nothing to check" in rows[0].probe


def test_an_unprobed_manifest_says_so_instead_of_claiming_dead(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "new.yaml").write_text(_manifest("new"), encoding="utf-8")
    rows, _ = build(manifests, src, _probe_index(tmp_path, []))
    assert rows[0].probe == "not probed yet"
    assert rows[0].tier == "blocked-endpoint"


def test_two_runs_over_the_same_inputs_agree(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    for name in ("b_source", "a_source", "c_source"):
        (manifests / "us" / "land" / f"{name}.yaml").write_text(_manifest(name), encoding="utf-8")
    index = _probe_index(tmp_path, [_ok(n) for n in ("a_source", "b_source", "c_source")])
    first, _ = build(manifests, src, index)
    second, _ = build(manifests, src, index)
    assert first == second
    assert [row.source_id for row in first] == ["a_source", "b_source", "c_source"]


def test_tiers_are_ordered_from_best_to_worst(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "a.yaml").write_text(_manifest("a_bad"), encoding="utf-8")
    (manifests / "us" / "land" / "b.yaml").write_text(_manifest("b_good"), encoding="utf-8")
    index = _probe_index(tmp_path, [_ok("b_good")])
    rows, _ = build(manifests, src, index)
    tiers = [row.tier for row in rows]
    order = [name for name, _ in TIERS]
    assert tiers == sorted(tiers, key=order.index)
    assert tiers[0] == "answers-keyless-open"


def test_the_method_filter_narrows_to_manifests_that_declare_it(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "scrape.yaml").write_text(
        _manifest("scraped", method="scrape"), encoding="utf-8"
    )
    (manifests / "us" / "land" / "api.yaml").write_text(_manifest("api_source"), encoding="utf-8")
    index = _probe_index(tmp_path, [_ok("scraped"), _ok("api_source")])
    all_rows, _ = build(manifests, src, index)
    api_rows, _ = build(manifests, src, index, method="api")
    assert {row.source_id for row in all_rows} == {"scraped", "api_source"}
    assert [row.source_id for row in api_rows] == ["api_source"]


def test_render_carries_the_counts_and_says_what_it_cannot_tell_you(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    (manifests / "us" / "land" / "ready.yaml").write_text(_manifest("ready"), encoding="utf-8")
    rows, counts = build(manifests, src, _probe_index(tmp_path, [_ok("ready")]))
    text = render(rows, counts)
    assert "2 manifest(s)" in text
    assert "1 served by a named adapter" in text
    assert "does not tell you" in text
    assert "declared=api" in text


def test_render_limit_says_how_many_it_hid(tmp_path: Path) -> None:
    manifests, src = _repo(tmp_path)
    for name in ("one", "two"):
        (manifests / "us" / "land" / f"{name}.yaml").write_text(_manifest(name), encoding="utf-8")
    index = _probe_index(tmp_path, [_ok("one"), _ok("two")])
    rows, counts = build(manifests, src, index)
    text = render(rows, counts, limit=1)
    assert "1 backlog entr(ies) not shown" in text
    assert "two" not in text


def test_failed_url_outranks_an_unchecked_one():
    """A source with one failed URL and one untestable URL is reported as dead, not untestable.

    The probe's source-level freshness demotes to `failed` when any URL fails, and the
    backlog has to agree: a source with one dead endpoint and one endpoint the probe
    could not test is dead, and describing it as merely untestable hides the failure
    from the list a person reads.
    """
    entry = {
        "id": "mixed_source",
        "urls": [
            {
                "url": "https://example.com/api",
                "status": "unchecked",
                "http_status": 400,
                "error": "HTTP 400 (not bare-checkable)",
            },
            {
                "url": "https://example.com/gone",
                "status": "failed",
                "http_status": 404,
                "error": "HTTP 404",
            },
        ],
    }
    verdict, answers, _gated = _probe_verdict(entry)
    assert not answers, "a source with a failed URL must not be reported as answering"
    assert "does not answer" in verdict, f"expected 'does not answer', got {verdict!r}"


def test_untestable_url_is_not_reported_as_dead():
    """A source whose only URL came back `unchecked` says so, rather than 'does not answer'."""
    entry = {
        "id": "openhistoricalmap",
        "urls": [
            {
                "url": "https://overpass-api.openhistoricalmap.org/api/interpreter",
                "status": "unchecked",
                "http_status": 400,
                "error": "HTTP 400 (not bare-checkable)",
            }
        ],
    }
    verdict, answers, _gated = _probe_verdict(entry)
    assert not answers
    assert "not bare-checkable" in verdict
