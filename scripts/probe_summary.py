#!/usr/bin/env python3
"""Render a `genealogy probe` index as a short Markdown report.

Written for the nightly probe workflow (`.github/workflows/probe.yml`) and for
reading by hand: `python3 scripts/probe_summary.py catalog/index.json`.

The summary answers one question per source - is it reachable right now - and
keeps the three verdicts apart, because they are three different claims:

  ok       every declared URL answered (a gated 401/403/429 counts as answering)
  failed   a URL is gone or does not answer; the source is not usable today
  unknown  the probe could not test the source: either the manifest declares no
           URLs (manual-only sources, whose records live in a town clerk's
           office), or a declared URL came back ``unchecked`` - a 400 from a URL
           the manifest itself types `query_endpoint`, which is an endpoint
           asking for a query rather than an endpoint that is gone

`unknown` must never be read as `ok`. A source with no URL has not been shown to
work; it has been shown to have nothing to probe, and a source whose query
endpoint answered the probe with 400 has been shown nothing at all.

Exit status is 0 always: the report is data, and the workflow decides what to do
about it. Use `--strict` to exit 1 when any source is `failed`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

VERDICTS = ("ok", "failed", "unknown")


def load(index_path: Path) -> dict:
    return json.loads(index_path.read_text(encoding="utf-8"))


def counts(entries: list[dict]) -> dict[str, int]:
    tally: dict[str, int] = dict.fromkeys(VERDICTS, 0)
    for entry in entries:
        verdict = entry.get("freshness", "unknown")
        tally[verdict if verdict in tally else "unknown"] += 1
    return tally


def _reason(entry: dict) -> str:
    """One line saying what went wrong, from the per-URL results."""
    parts = []
    for url in entry.get("urls", []):
        if url.get("status") == "ok":
            continue
        detail = url.get("error") or f"HTTP {url.get('http_status')}"
        parts.append(f"`{url.get('url')}` - {detail}")
    return "; ".join(parts) or "no URLs declared; nothing to probe"


def render(index: dict) -> str:
    entries = index.get("entries", [])
    tally = counts(entries)
    generated = index.get("generated_at", "(no timestamp)")
    lines = [
        "# Source freshness",
        "",
        f"Checked {generated} - **{len(entries)} sources: "
        f"{tally['ok']} ok, {tally['failed']} failed, {tally['unknown']} unknown**.",
        "",
    ]

    for verdict in ("failed", "unknown"):
        flagged = [e for e in entries if e.get("freshness") == verdict]
        if not flagged:
            continue
        lines.append(f"## {verdict} ({len(flagged)})")
        lines.append("")
        for entry in sorted(flagged, key=lambda e: e.get("id", "")):
            licence = (entry.get("licence") or {}).get("status", "unknown")
            lines.append(f"- **{entry.get('id')}** ({licence}) - {_reason(entry)}")
        lines.append("")

    if tally["failed"] == 0:
        lines += ["## Nothing failed", "", "Every declared URL answered.", ""]

    lines += [
        "---",
        "",
        "`unknown` means the probe could not test the source: it declares no URLs - a "
        "manual-only source whose records are looked up in person - or a declared URL "
        "came back `unchecked`, a 400 from an endpoint the manifest itself types "
        "`query_endpoint` "
        "and a bare request cannot query. Neither has been shown to work, only shown to "
        "be untestable this way.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("--")]
    strict = "--strict" in argv
    if len(args) != 1:
        print("usage: probe_summary.py <index.json> [--strict]", file=sys.stderr)
        return 2

    index = load(Path(args[0]))
    report = render(index)
    print(report, end="")

    if strict and counts(index.get("entries", []))["failed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
