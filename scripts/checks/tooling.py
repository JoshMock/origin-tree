"""Gates that run an external tool: ruff, pytest, and the dependency audit."""
from __future__ import annotations

import tempfile
from pathlib import Path

from . import WARNINGS, Failure, _run, _which


def check_dependency_audit() -> None:
    """Audit the locked dependency set for known advisories.

    Deliberately in --full (pre-push), not the fast path: it reaches the network, and a
    pre-commit hook that needs the network gets bypassed. This project's uv has no audit
    subcommand, so the lock is exported and pip-audit runs through uvx.
    """
    if not _which("uvx"):
        WARNINGS.append("dependency audit skipped: uvx not found, so advisories were not checked")
        return
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        requirements = Path(tmp) / "requirements.txt"
        code, out = _run(
            ["uv", "export", "--no-emit-project", "--no-hashes", "-o", str(requirements)]
        )
        if code != 0:
            raise Failure(f"dependency audit could not export the lock:\n{out}")
        code, out = _run(["uvx", "pip-audit", "-r", str(requirements)])
        if code != 0:
            raise Failure(f"dependency audit found advisories:\n{out}")


def run_ruff_check() -> None:
    """``ruff check`` must pass. Skipped with a warning when ruff is absent."""
    if not _which("ruff"):
        WARNINGS.append("ruff check skipped: ruff not found")
        return
    code, out = _run(["ruff", "check", "."])
    if code != 0:
        raise Failure(f"ruff check failed:\n{out}")


def run_ruff_format() -> None:
    """``ruff format --check`` must pass. Skipped with a warning when ruff is absent."""
    if not _which("ruff"):
        WARNINGS.append("ruff format skipped: ruff not found")
        return
    code, out = _run(["ruff", "format", "--check", "."])
    if code != 0:
        raise Failure(f"ruff format failed:\n{out}")


def run_pytest() -> None:
    """The test suite must pass."""
    code, out = _run(["uv", "run", "pytest", "-q", "--tb=line"])
    if code != 0:
        raise Failure(f"pytest failed:\n{out}")
