#!/usr/bin/env python3
"""Verify a file's sha256 against an expected value.

The demo dataset is fetched rather than vendored, so the Makefile pins the URL
and its sha256. This script is the loud failure when the bytes on disk do not
match: a silently swapped dataset would defeat the whole point of pinning.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        print(f"Usage: {sys.argv[0]} <file> <expected_sha256>", file=sys.stderr)
        return 2
    file_path = Path(args[0])
    expected = args[1]
    if not file_path.exists():
        print(f"error: {file_path} does not exist", file=sys.stderr)
        return 1
    computed = hashlib.sha256(file_path.read_bytes()).hexdigest()
    if computed != expected:
        print(f"error: checksum mismatch for {file_path}", file=sys.stderr)
        print(f"  expected: {expected}", file=sys.stderr)
        print(f"  computed: {computed}", file=sys.stderr)
        return 1
    print(f"verified {file_path} (sha256 {computed})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
