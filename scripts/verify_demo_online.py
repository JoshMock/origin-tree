#!/usr/bin/env python3
"""Verify the online demo report contains the pinned Chronicling America page.

The demo's narrative depends on the 1820 runaway-enslavement advert from the
Alexandria gazette & daily advertiser (image 3), whose LOC page id is
``sn83026170/1820-03-20``. If that page id is absent from the rendered report,
the cross-dataset claim the demo is meant to show has silently broken - the
LOC collection may have changed, the adapter may have regressed, or the
post-filter may have dropped the hit. Fail loudly rather than rendering a
report that hides the gap.

The script also accepts an expected mention count and warns (does not fail)
when the observed count differs, since LOC re-indexes over time and the
number is not deterministic in the way the offline demo is.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

#: The LOC page id the demo narrative depends on. Pinned here so a drift is
#: visible in one place rather than scattered across the Makefile and docs.
PINNED_PAGE_ID = "sn83026170/1820-03-20"

#: The observed mention count from the probe run on 2026-10-27. LOC re-indexes
#: over time, so a mismatch is a warning, not a failure.
OBSERVED_MENTION_COUNT = 38


def _count_mentions(text: str) -> int:
    """Count the newspaper-mention entries in a rendered report.

    The Markdown renderer emits ``- **<date>** - <title>`` under a
    ``## Newspaper mentions`` heading; the HTML renderer emits the same
    entries as ``<li>`` rows. Both start with the mention's date in bold,
    so counting bold-prefixed list items under that heading is enough for
    either format without parsing the full structure.

    The Timeline section also uses the same ``- **<date>** - <event>`` format
    for GEDCOM events, so the count must be scoped to the Newspaper mentions
    section only - otherwise the verifier would count GEDCOM events as
    newspaper mentions and report a number that does not match the artifact
    it verifies.
    """
    # Markdown: extract the Newspaper mentions section, then count list items
    md_match = re.search(
        r"^## Newspaper mentions\s*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL
    )
    if md_match:
        section = md_match.group(1)
        md_count = len(re.findall(r"^- \*\*[^*]+\*\* - ", section, re.MULTILINE))
    else:
        md_count = 0
    # HTML: <li><strong>...</strong> - ... under the Newspaper mentions heading
    html_match = re.search(r"<h2>Newspaper mentions</h2>\s*(.*?)(?=<h2>|\Z)", text, re.DOTALL)
    if html_match:
        section = html_match.group(1)
        html_count = len(re.findall(r"<li><strong>[^<]+</strong> - ", section))
    else:
        html_count = 0
    return max(md_count, html_count)


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        print(
            f"Usage: {sys.argv[0]} <report-file> [<expected-mention-count>]",
            file=sys.stderr,
        )
        return 2
    path = Path(args[0])
    expected_count = int(args[1]) if len(args) > 1 else OBSERVED_MENTION_COUNT
    if not path.exists():
        print(f"error: {path} does not exist", file=sys.stderr)
        return 1
    text = path.read_text(encoding="utf-8")
    if PINNED_PAGE_ID not in text:
        print(
            f"error: pinned page id {PINNED_PAGE_ID} not found in {path}",
            file=sys.stderr,
        )
        print(
            "the demo's narrative depends on that hit; the LOC collection may have changed",
            file=sys.stderr,
        )
        return 1
    observed = _count_mentions(text)
    print(f"verified {path}: pinned page {PINNED_PAGE_ID} present, {observed} mention(s)")
    if observed != expected_count:
        print(
            f"warn: observed {observed} mention(s), expected {expected_count}; "
            "LOC re-indexes over time, so the count is not deterministic",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
