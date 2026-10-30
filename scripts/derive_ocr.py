#!/usr/bin/env python3
"""Derive plain text from the ALTO OCR a review file cites.

    uv run python scripts/derive_ocr.py reviews/<page>.yaml

Why a script and a committed file, rather than a check that fetches: the check
that reads these claims has to run offline. A pre-push gate that reaches the
Library of Congress makes every push depend on loc.gov answering, and a gate that
flakes gets bypassed. So the text is derived once, committed beside the review
file, and the checks read the copy. ``reviews/ocr/<page>.meta.yaml`` records the
URL it came from and the sha256 of the bytes, so the copy can be re-derived and
compared by anyone.

The text is one line per ALTO text block, blocks separated by a blank line, in the
order the OCR gives them. That is the same order the reading error came from, so
the file keeps the multi-column interleaving visible instead of tidying it away.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "reviews" / "ocr"
TIMEOUT_SECONDS = 120


def _local_name(tag: str) -> str:
    """An element's name without its namespace.

    Matched by local name rather than by namespace because ALTO ships in several
    versions (``ns-v2``, ``ns-v3``, ``ns-v4``) and a parser pinned to one of them
    returns no text at all for the others - silently, which would reach the review
    check as "the page never names the subject" on every claim.
    """
    return tag.rsplit("}", 1)[-1]


def alto_version(alto_bytes: bytes) -> str:
    """The ALTO namespace version the file declares, or "unknown".

    Recorded rather than assumed: the derivation now reads every version, so a
    meta file that hard-codes "v2" would be wrong about its own input the first
    time loc.gov hands back a v3 page.
    """
    match = re.search(rb"alto/ns-(v\d+)#", alto_bytes[:4000])
    return match.group(1).decode("ascii") if match else "unknown"


def text_by_block(alto_bytes: bytes) -> str:
    """One line per text block: the OCR's reading order, nothing reflowed."""
    root = ET.fromstring(alto_bytes)
    blocks: list[str] = []
    for block in root.iter():
        if _local_name(block.tag) != "TextBlock":
            continue
        lines: list[str] = []
        for line in block.iter():
            if _local_name(line.tag) != "TextLine":
                continue
            content = " ".join(
                string.get("CONTENT") or ""
                for string in line
                if _local_name(string.tag) == "String"
            )
            if content.strip():
                lines.append(content.strip())
        if lines:
            blocks.append(" ".join(lines))
    return "\n\n".join(blocks) + "\n"


def page_source(review_path: Path) -> tuple[str, str]:
    """The OCR URL and the page id a review file cites."""
    import yaml

    review = yaml.safe_load(review_path.read_text(encoding="utf-8")) or {}
    url = (review.get("page") or {}).get("ocr_source")
    if not url:
        raise SystemExit(f"{review_path}: no page.ocr_source to derive text from")
    return url, review_path.stem


def _previous_field(meta_path: Path, field: str) -> str | None:
    """Read one scalar out of an existing .meta.yaml, or ``None`` if it is not there."""
    if not meta_path.is_file():
        return None
    match = re.search(rf'^{field}: "?([^"\n]+)"?', meta_path.read_text(encoding="utf-8"), re.M)
    return match.group(1) if match else None


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "origin-tree/0.1 (deriving ALTO)"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read()


def derive(review_path: Path, out_dir: Path, *, keep_alto: bool = False) -> tuple[Path, Path]:
    url, stem = page_source(review_path)
    alto_bytes = fetch(url)
    text = text_by_block(alto_bytes)
    if not re.search(r"[A-Za-z]{3}", text):
        raise SystemExit(f"{url}: the ALTO has no readable text; refusing to write an empty page")

    out_dir.mkdir(parents=True, exist_ok=True)
    text_path = out_dir / f"{stem}.txt"
    meta_path = out_dir / f"{stem}.meta.yaml"
    text_path.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(alto_bytes).hexdigest()
    review_label = (
        review_path.relative_to(ROOT) if review_path.is_relative_to(ROOT) else review_path
    )
    # Keep the recorded date unless the derivation actually changed. Re-writing it
    # on every run would leave a diff in a file nobody edited, and a diff nobody
    # can explain is a diff nobody reads.
    previous = _previous_field(meta_path, "text_sha256")
    derived_on = (
        _previous_field(meta_path, "derived_on")
        if previous == hashlib.sha256(text.encode("utf-8")).hexdigest()
        else None
    ) or date.today().isoformat()
    meta_path.write_text(
        "# Derived OCR text for one reviewed page. Committed so the review checks run\n"
        "# offline. Re-derive with `uv run python scripts/derive_ocr.py <review file>` and\n"
        "# compare sha256; a mismatch means the upstream OCR changed under us.\n"
        f'page_stem: "{stem}"\n'
        f'review_file: "{review_label}"\n'
        f'source_url: "{url}"\n'
        f'source_format: "ALTO {alto_version(alto_bytes)}"\n'
        f'alto_sha256: "{digest}"\n'
        f'text_sha256: "{hashlib.sha256(text.encode("utf-8")).hexdigest()}"\n'
        f"words: {len(text.split())}\n"
        f'derived_on: "{derived_on}"\n',
        encoding="utf-8",
    )
    if keep_alto:
        (out_dir / f"{stem}.alto.xml").write_bytes(alto_bytes)
    return text_path, meta_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Derive plain text from the ALTO OCR a review file cites."
    )
    parser.add_argument("review", nargs="+", type=Path, help="review file(s) under reviews/")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--keep-alto",
        action="store_true",
        help="also write the raw ALTO XML (large; not needed by the checks)",
    )
    args = parser.parse_args(argv)

    for review_path in args.review:
        if not review_path.exists():
            raise SystemExit(f"no such review file: {review_path}")
        text_path, meta_path = derive(review_path, args.out_dir, keep_alto=args.keep_alto)
        words = len(text_path.read_text(encoding="utf-8").split())
        print(f"{review_path.name}: {words} words -> {text_path.relative_to(ROOT)}")
        print(f"  provenance -> {meta_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
