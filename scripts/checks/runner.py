"""Run one quality gate by name, a group, or the whole suite.

Each gate is independent, so a failing gate is reproduced and rerun on its own:
``uv run python -m scripts.checks <name>``, or the matching ``mise run check:<name>``.
"""

from __future__ import annotations

import argparse
import sys

from . import WARNINGS, Failure
from .registry import CHECKS, QualityGate


def _select(name: str | None, group: str | None, run_all: bool) -> list[QualityGate]:
    if name is not None:
        for gate in CHECKS:
            if gate.name == name:
                return [gate]
        raise SystemExit(f"unknown quality gate {name!r}; run with --list to see them")
    if run_all or group == "full":
        return list(CHECKS)
    return [gate for gate in CHECKS if gate.group == "fast"]


def _run_gate(gate: QualityGate) -> bool:
    try:
        gate.run()
    except Failure as exc:
        print(f"FAIL  {gate.label}")
        # Indented, and the whole message: the detail IS the fix instruction.
        print(f"      {exc}")
        return False
    except Exception as exc:  # a broken gate is a failure, never a silent pass
        print(f"FAIL  {gate.label} (gate itself raised)")
        print(f"      {type(exc).__name__}: {exc}")
        return False
    print(f"ok    {gate.label}")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gate", nargs="?", help="name of one gate to run")
    parser.add_argument("--all", action="store_true", help="run every gate")
    parser.add_argument("--full", action="store_true", help="alias for --all")
    parser.add_argument("--group", choices=("fast", "full"), help="run a group of gates")
    parser.add_argument("--list", action="store_true", help="list the gates and exit")
    args = parser.parse_args(argv)

    if args.list:
        for gate in CHECKS:
            print(f"check:{gate.name:<34} {gate.description}")
        return 0

    failures = 0
    for gate in _select(args.gate, args.group, args.all or args.full):
        if not _run_gate(gate):
            failures += 1

    if WARNINGS:
        print(f"\n{len(WARNINGS)} advisory finding(s), none blocking:")
        for warning in WARNINGS:
            print(f"  warn  {warning}")

    if failures:
        print(f"\n{failures} quality gate(s) failed. Fix them before committing.")
        return 1
    print("\nall quality gates passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
