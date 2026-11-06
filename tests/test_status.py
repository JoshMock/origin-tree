"""Tests for the status page's two claims that can be wrong without looking wrong.

The page tells Josh what is waiting on him and links the file that explains it. Both halves
fail quietly when they fail: a link to something the remote does not have 404s for the only
person who reads the page, and a decisions list that drops a row looks exactly like a list
with nothing to drop. So these pin the link rule (committed, clean, pushed - and no link
without an upstream, which is the case that asked for a file the remote had never seen) and
the parsing of the plan table the list is fed from.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_status():
    spec = importlib.util.spec_from_file_location(
        "status_under_test", ROOT / "scripts" / "status.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


status = _load_status()


# `.githooks/pre-push` runs this suite. A push from a linked worktree exports
# GIT_DIR (and GIT_PREFIX) into the hook; inherited, they make the throwaway repos
# below answer for the hook's repo instead - `git -C <tmp> commit` reports the tmp
# file as never added, and the four link tests fail. `-C` does not override GIT_DIR,
# so clear git's repo-locating variables before anything here shells out: the hook
# sets the first two, the rest steer git the same way from other git contexts.
HOOK_GIT_ENV = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_PREFIX",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
)


@pytest.fixture(autouse=True)
def no_git_env_from_the_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in HOOK_GIT_ENV:
        monkeypatch.delenv(name, raising=False)


def git(repo: Path, *args: str) -> None:
    result = subprocess.run(
        [
            "git",
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            # A throwaway repo has no secret key. If the developer's global
            # config sets commit.gpgsign=true, the commit dies with exit 128
            # and a bare CalledProcessError hides the gpg message.
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            "-C",
            str(repo),
            *args,
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        output = (result.stdout + result.stderr).strip()
        raise AssertionError(
            f"git {' '.join(args)} failed ({result.returncode}) in {repo}:\n{output}"
        )


def make_repo(tmp_path: Path, name: str = "work") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "readme.md").write_text("hello\n", encoding="utf-8")
    git(repo, "add", "readme.md")
    git(repo, "commit", "-q", "-m", "first")
    return repo


def add_remote(repo: Path, tmp_path: Path, push: bool) -> None:
    bare = tmp_path / "origin.git"
    if not bare.exists():
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, capture_output=True)
        git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
    git(repo, "remote", "add", "origin", str(bare))
    if push:
        git(repo, "push", "-q", "-u", "origin", "main")


def test_a_committed_clean_pushed_file_gets_a_link(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    add_remote(repo, tmp_path, push=True)
    url = status._github_blob(repo, "readme.md")
    assert url is not None
    assert url.endswith("/blob/main/readme.md")


def test_no_upstream_means_no_link(tmp_path: Path) -> None:
    # The defect this exists for: with a remote but no upstream, `git rev-list @{u}..HEAD`
    # fails and prints nothing, and empty output read as "nothing ahead" produced a URL for a
    # file the remote had never seen.
    repo = make_repo(tmp_path)
    add_remote(repo, tmp_path, push=False)
    assert status._github_blob(repo, "readme.md") is None


def test_unpushed_or_dirty_means_no_link(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    add_remote(repo, tmp_path, push=True)
    (repo / "readme.md").write_text("changed\n", encoding="utf-8")
    assert status._github_blob(repo, "readme.md") is None  # dirty
    git(repo, "add", "readme.md")
    git(repo, "commit", "-q", "-m", "second")
    assert status._github_blob(repo, "readme.md") is None  # clean, but ahead of the remote


def test_untracked_file_means_no_link(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    add_remote(repo, tmp_path, push=True)
    (repo / "other.md").write_text("x\n", encoding="utf-8")
    assert status._github_blob(repo, "other.md") is None


def test_no_git_repo_means_no_link(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "readme.md").write_text("x\n", encoding="utf-8")
    assert status._github_blob(plain, "readme.md") is None


def test_a_where_cell_reads_as_a_command_a_file_or_prose() -> None:
    assert status._where("`genealogy backlog --method api`")["kind"] == "command"
    explicit = status._where("`origin-tree:README.md`")
    assert explicit["kind"] == "file"
    assert explicit["text"] == "origin-tree:README.md"
    prose = status._where("the branch-hygiene rule")
    assert prose["kind"] == "prose"
    assert prose["url"] is None


PLAN_TEMPLATE = """# Plan

## Awaiting a decision from Josh

| # | What needs your call | What it decides | Where to read it | Since |
|---|---|---|---|---|
| D1 | **Pick the adapters** - the last step of task 2.19 | Detail mentioning licence CC BY-NC-ND 2.0 here. | `genealogy backlog --method api` | 2026-10-29 |
| D2 | **A schema call** | Detail. | `llm-wiki:genealogy/architecture/cataloging-a-source.md` | 2026-10-29 |

## Phases and tasks

| # | Task | Est | Leverage | Done when |
|---|---|---|---|---|
| 2.19 | Adapter backlog | 2h | Delegable | Done 2026-10-29 |
| 4.2 | Something | 2h | Delegable | **Drafted, awaiting Josh's review** - read it |
| 4.3 | Another | 2h | Delegable | **Drafted 2026-10-27, awaiting Josh's conclusions** |

## Progress log

| Date | Change |
|---|---|
| 2026-10-25 | Tasks 1.1 and 1.2 done. 1.2 still needs Josh's by-hand schema review before 1.4. |
"""


@pytest.fixture
def fake_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    plan = tmp_path / "mvp-plan.md"
    plan.write_text(PLAN_TEMPLATE, encoding="utf-8")
    monkeypatch.setattr(status, "PLAN", plan)
    return plan


def test_the_table_is_parsed_and_the_task_net_is_separate(fake_plan: Path) -> None:
    result = status.collect_decisions()
    assert [row["id"] for row in result["rows"]] == ["D1", "D2"]
    assert result["count"] == 2
    assert "Pick the adapters" in result["rows"][0]["title"]
    # A task row that says it is waiting on Josh shows up even though nobody moved it into the
    # table, and the one naming task 2.19 - already row D1 - does not appear twice.
    assert [item["id"] for item in result["also"]] == ["4.2", "4.3"]


def test_a_log_row_is_not_mistaken_for_a_task(fake_plan: Path) -> None:
    assert "2026-10-25" not in [item["id"] for item in status.collect_decisions()["also"]]


def test_a_licence_version_is_not_read_as_a_task_id(fake_plan: Path) -> None:
    # D1's detail carries "CC BY-NC-ND 2.0". Read as a task id, that would suppress a genuinely
    # pending task 2.0 from the net below - which is why task ids are only read as "task 2.19".
    pending = fake_plan.read_text(encoding="utf-8").rstrip()
    fake_plan.write_text(
        pending + "\n| 2.0 | Zero | 2h | Delegable | **Drafted, awaiting Josh's review** |\n",
        encoding="utf-8",
    )
    assert "2.0" in [item["id"] for item in status.collect_decisions()["also"]]


def test_a_missing_plan_says_so_instead_of_claiming_emptiness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status, "PLAN", tmp_path / "nope.md")
    result = status.collect_decisions()
    assert result["available"] is False
    assert result["rows"] == []
