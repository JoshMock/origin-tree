#!/usr/bin/env python3
"""Render one static HTML page describing the current state of this repo.

Reads real state, invents nothing:

* git -- branch, HEAD, dirty files, ahead/behind, recent commits, unmerged branches
* the plan -- task table parsed from ``llm-wiki/genealogy/plan/mvp-plan.md``
* the catalog -- every ``sources/**/*.yaml`` manifest, counted by licence status
* the nightly probe -- ``probe/index.json`` from the ``probe`` branch
* tests and guardrails -- by running them, unless ``--fast`` says not to

Output is a single self-contained file: no fonts, no scripts, no network. Read it on a
phone.

Usage::

    python3 scripts/status.py                    # writes site/status.html
    python3 scripts/status.py --out /tmp/x.html
    python3 scripts/status.py --json             # print the data, no HTML
    python3 scripts/status.py --fast             # skip pytest and checks.py
"""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLAN = Path("/opt/data/home/Code/llm-wiki/genealogy/plan/mvp-plan.md")
PROBE_REF = "origin/probe:probe/index.json"


def run(args: list[str], timeout: int = 120) -> tuple[int, str]:
    """Run a command in the repo root, returning (exit code, combined output)."""
    try:
        done = subprocess.run(
            args,
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        return 1, f"{type(exc).__name__}: {exc}"
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def git(*args: str, timeout: int = 60) -> str:
    """Run a git command and return its stripped stdout, or "" on failure."""
    code, out = run(["git", *args], timeout=timeout)
    return out.strip() if code == 0 else ""


def collect_git() -> dict:
    """Branch, HEAD, working-tree state and recent history."""
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    commit = git("rev-parse", "--short", "HEAD")
    subject = git("log", "-1", "--format=%s")
    committed_at = git("log", "-1", "--format=%cI")

    counts = git("rev-list", "--left-right", "--count", "HEAD...@{u}") if branch else ""
    ahead = behind = None
    if counts:
        parts = counts.split()
        if len(parts) == 2:
            ahead, behind = int(parts[0]), int(parts[1])

    dirty = [line for line in git("status", "--porcelain").splitlines() if line.strip()]

    commits = []
    for line in git("log", "-12", "--format=%h\x1f%cI\x1f%s").splitlines():
        parts = line.split("\x1f")
        if len(parts) == 3:
            commits.append({"hash": parts[0], "date": parts[1], "subject": parts[2]})

    branches = []
    for line in git("branch", "-vv", "--no-color", "--sort=-committerdate").splitlines():
        # git branch -vv prefixes: "* " for current, "+ " for worktree, "  " for others.
        # Strip the prefix, then parse "name sha [track] subject" or "name sha subject".
        line = line[2:] if line.startswith(("* ", "+ ")) else line.strip()
        if not line or " -> " in line:
            continue
        parts = line.split(None, 2)
        if len(parts) < 2:
            continue
        name = parts[0]
        if name in {"main", "master"}:
            continue
        # "sha [origin/name: ahead 2] subject" or "sha subject"
        rest = parts[2] if len(parts) > 2 else ""
        parts = rest.split(None, 1)
        if len(parts) < 2:
            continue
        sha, tail = parts
        track = ""
        m = re.match(r"\[([^\]]+)\]\s*(.*)", tail)
        if m:
            track, tail = m.group(1), m.group(2)
        branches.append({"name": name, "hash": sha, "track": track, "subject": tail})

    worktrees = []
    for line in git("worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            worktrees.append(line.split(" ", 1)[1])

    return {
        "branch": branch,
        "commit": commit,
        "subject": subject,
        "committed_at": committed_at,
        "ahead": ahead,
        "behind": behind,
        "dirty_count": len(dirty),
        "dirty": dirty[:12],
        "commits": commits,
        "branches": branches,
        "worktrees": worktrees,
    }


def _strip_links(text: str) -> str:
    """Turn markdown links into their text and drop bold/italic markers."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("**", "").replace("__", "")
    return re.sub(r"\s+", " ", text).strip()


def collect_plan() -> dict:
    """Parse the plan's task tables into rows grouped by phase."""
    if not PLAN.exists():
        return {"available": False, "path": str(PLAN), "phases": [], "done": 0, "total": 0}

    phases: list[dict] = []
    current: dict | None = None
    for line in PLAN.read_text(encoding="utf-8").splitlines():
        if line.startswith("### "):
            current = {"phase": _strip_links(line[4:]), "tasks": []}
            phases.append(current)
            continue
        if current is None or not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2 or not re.match(r"^\d+(\.\d+)?$", cells[0]):
            continue
        task_id = cells[0]
        title = _strip_links(cells[1])
        est = cells[2] if len(cells) > 2 else ""
        done_cell = _strip_links(cells[-1])
        low = done_cell.lower()
        # "Done" must be the first word. "Half done" is a partial task, not a finished
        # one, and matching the substring anywhere in the cell counted it as done.
        if low.startswith("done"):
            status = "done"
        elif "blocked" in low:
            status = "blocked"
        elif "deferred" in low:
            status = "deferred"
        else:
            status = "open"
        # The "done when" cell starts with the completion note; keep it short.
        note = done_cell.split("-", 1)[-1].strip() if "-" in done_cell else done_cell
        current["tasks"].append(
            {
                "id": task_id,
                "title": title,
                "est": est,
                "status": status,
                "note": note[:400],
            }
        )

    phases = [p for p in phases if p["tasks"]]
    tasks = [t for p in phases for t in p["tasks"]]
    return {
        "available": True,
        "path": str(PLAN),
        "phases": phases,
        "done": sum(1 for t in tasks if t["status"] == "done"),
        "total": len(tasks),
    }


def _load_yaml(path: Path):
    """Parse one manifest, or return a string saying why it could not be parsed."""
    try:
        import yaml
    except ImportError:
        return "PyYAML is not installed for this interpreter - run under `uv run python`"
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"


def collect_sources() -> dict:
    """Every source manifest, counted by licence status and country."""
    manifests = sorted((ROOT / "sources").rglob("*.yaml"))
    by_licence: dict[str, int] = {}
    by_country: dict[str, int] = {}
    searchable = []
    broken = []
    for path in manifests:
        data = _load_yaml(path)
        if not isinstance(data, dict) or "id" not in data:
            reason = data if isinstance(data, str) else "no id field"
            broken.append(f"{path.relative_to(ROOT)} - {reason}")
            continue
        status = (data.get("licence") or {}).get("status") or "missing"
        by_licence[status] = by_licence.get(status, 0) + 1
        country = path.relative_to(ROOT).parts[1]
        by_country[country] = by_country.get(country, 0) + 1
        if "search" in data:
            searchable.append(
                {
                    "id": data["id"],
                    "title": _strip_links(str(data.get("title", ""))),
                    "licence": status,
                    "kind": str(data.get("kind", "")),
                }
            )
    return {
        "total": len(manifests),
        "by_licence": by_licence,
        "by_country": dict(sorted(by_country.items(), key=lambda kv: -kv[1])),
        "searchable": searchable,
        "broken": broken,
    }


def collect_adapters() -> list[dict]:
    """Source adapters, found by their docstring convention ``<Name> adapter: ...``.

    A module is an adapter when its first docstring line names it one. That is the
    convention every adapter in this repo already follows, and it means a new adapter
    appears on this page without anyone editing this script.
    """
    import ast

    adapters = []
    for path in sorted((ROOT / "src" / "genealogy").glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        doc = (ast.get_docstring(tree) or "").strip().split("\n")[0]
        if "adapter:" not in doc.lower():
            continue
        adapters.append({"module": path.stem, "doc": doc[:120]})
    return adapters


def collect_probe() -> dict:
    """The newest nightly probe snapshot, read from the ``probe`` branch."""
    code, raw = run(["git", "show", PROBE_REF], timeout=60)
    if code != 0:
        return {"available": False, "error": "no probe snapshot on the probe branch"}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {"available": False, "error": f"unreadable probe snapshot: {exc}"}

    entries = data.get("entries") or []
    tally: dict[str, int] = {}
    failed = []
    for entry in entries:
        freshness = str(entry.get("freshness") or "unknown")
        tally[freshness] = tally.get(freshness, 0) + 1
        if freshness in {"failed", "dead"}:
            urls = [u.get("url", "") for u in (entry.get("urls") or [])]
            failed.append(
                {
                    "id": str(entry.get("id", "")),
                    "title": _strip_links(str(entry.get("title", ""))),
                    "freshness": freshness,
                    "url": urls[0] if urls else "",
                }
            )
    return {
        "available": True,
        "generated_at": data.get("generated_at", ""),
        "total": len(entries),
        "tally": tally,
        "failed": failed,
    }


def collect_checks(fast: bool) -> dict:
    """Test count and guardrail state, by running them."""
    if fast:
        return {"skipped": True}

    code, out = run(["uv", "run", "pytest", "-q"], timeout=300)
    tests = {"ok": code == 0, "summary": ""}
    for line in reversed(out.splitlines()):
        if "passed" in line or "failed" in line or "error" in line:
            tests["summary"] = line.strip()[:120]
            break
    if not tests["summary"]:
        tests["summary"] = "pytest produced no summary line"

    code, out = run(["uv", "run", "python", "scripts/checks.py"], timeout=300)
    checks = {"ok": code == 0, "lines": []}
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("ok ") or stripped.startswith("FAIL") or stripped.startswith("warn"):
            checks["lines"].append(stripped[:110])
    checks["ok"] = code == 0 and bool(checks["lines"])
    return {"skipped": False, "tests": tests, "guardrails": checks}


def collect(fast: bool = False) -> dict:
    """Assemble the whole page's data. Nothing here is invented."""
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "repo": str(ROOT),
        "git": collect_git(),
        "plan": collect_plan(),
        "sources": collect_sources(),
        "adapters": collect_adapters(),
        "probe": collect_probe(),
        "checks": collect_checks(fast),
    }


CSS = """
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:#0b0f14;color:#dbe4ee;font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
a{color:#7cc4ff}
.wrap{max-width:900px;margin:0 auto;padding:14px 14px 40px}
header{position:sticky;top:0;z-index:2;background:#0b0f14f2;backdrop-filter:blur(6px);border-bottom:1px solid #1d2733;padding:10px 14px;margin:-14px -14px 14px}
h1{font-size:16px;margin:0 0 2px;font-weight:650;letter-spacing:.2px}
h1 .sha{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:#8fa6bd;font-weight:400}
.sub{color:#7d8fa3;font-size:12px}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:#7d8fa3;margin:22px 0 8px;font-weight:600}
.card{background:#111823;border:1px solid #1d2733;border-radius:12px;padding:12px 14px;margin:0 0 10px}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600;border:1px solid transparent}
.good{background:#12341f;color:#6ee7a0;border-color:#1e5c33}
.bad{background:#3a1418;color:#ff8b93;border-color:#6b2530}
.warn{background:#3a2c10;color:#f0c674;border-color:#6b5320}
.mute{background:#1a2330;color:#93a7bd;border-color:#25313f}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px}
.stat{background:#0e1620;border:1px solid #1d2733;border-radius:10px;padding:9px 11px}
.stat b{display:block;font-size:22px;line-height:1.15;font-variant-numeric:tabular-nums}
.stat span{font-size:11px;color:#7d8fa3;text-transform:uppercase;letter-spacing:.06em}
table{width:100%;border-collapse:collapse;font-size:13px}
td,th{padding:6px 6px 6px 0;text-align:left;vertical-align:top;border-bottom:1px solid #17212c}
th{color:#7d8fa3;font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.06em}
tr:last-child td{border-bottom:0}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;color:#8fa6bd}
.bar{height:8px;background:#1a2330;border-radius:999px;overflow:hidden;margin:6px 0 4px}
.bar>i{display:block;height:100%;background:#3f8f5f}
ul{margin:6px 0 0;padding-left:18px}
li{margin:2px 0}
.done td{color:#6c7f93}
.note{color:#93a7bd;font-size:12px}
.trunc{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
"""


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def pill(text: str, cls: str) -> str:
    return f'<span class="pill {cls}">{esc(text)}</span>'


def render(data: dict) -> str:
    git_ = data["git"]
    plan = data["plan"]
    sources = data["sources"]
    probe = data["probe"]
    checks = data["checks"]

    ahead = git_.get("ahead")
    if ahead is None:
        sync = pill("no upstream", "mute")
    elif ahead == 0 and (git_.get("behind") or 0) == 0:
        sync = pill("in sync", "good")
    else:
        sync = pill(f"↑{ahead} ↓{git_.get('behind') or 0}", "warn")

    dirty = git_["dirty_count"]
    dirty_pill = pill("clean", "good") if dirty == 0 else pill(f"{dirty} dirty", "warn")

    if checks.get("skipped"):
        tests_pill = pill("not run (--fast)", "mute")
        guard_pill = pill("not run (--fast)", "mute")
    else:
        tests_pill = pill("pass", "good") if checks["tests"]["ok"] else pill("FAIL", "bad")
        guard_pill = pill("pass", "good") if checks["guardrails"]["ok"] else pill("FAIL", "bad")

    total_tasks = plan.get("total") or 0
    done_tasks = plan.get("done") or 0
    pct = round(100 * done_tasks / total_tasks) if total_tasks else 0

    open_tasks = [t for p in plan.get("phases", []) for t in p["tasks"] if t["status"] != "done"]

    parts: list[str] = []
    add = parts.append

    add(
        f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark">
<title>Origin Tree status</title><style>{CSS}</style></head><body><div class="wrap">
<header><h1>Origin Tree <span class="sha">{esc(git_["branch"])} @ {esc(git_["commit"])}</span></h1>
<div class="sub">{esc(git_["subject"])} · built {esc(data["generated_at"])}</div></header>"""
    )

    add('<h2>Now</h2><div class="grid">')
    add(f'<div class="stat"><b>{esc(git_["commit"])}</b><span>HEAD</span></div>')
    add(f'<div class="stat"><b>{dirty}</b><span>dirty files</span></div>')
    add(f'<div class="stat"><b>{done_tasks}/{total_tasks}</b><span>plan tasks</span></div>')
    add(
        f'<div class="stat"><b>{esc(probe.get("tally", {}).get("ok", "-"))}</b>'
        f"<span>sources ok</span></div>"
    )
    add(
        f'<div class="stat"><b>{esc(sources["total"])}</b><span>manifests</span></div>'
        f'<div class="stat"><b>{esc(len(data["adapters"]))}</b><span>adapters</span></div>'
    )
    add("</div>")

    add('<div class="card">')
    add(
        f"<div>sync {sync} &nbsp; tree {dirty_pill} &nbsp; tests {tests_pill} "
        f"&nbsp; guardrails {guard_pill}</div>"
    )
    if not checks.get("skipped"):
        add(f'<div class="note mono">{esc(checks["tests"]["summary"])}</div>')
        failed = [ln for ln in checks["guardrails"]["lines"] if not ln.startswith("ok ")]
        if failed:
            add('<ul class="note">' + "".join(f"<li>{esc(x)}</li>" for x in failed) + "</ul>")
    add("</div>")

    if dirty:
        add('<div class="card"><div class="mono">')
        add("<br>".join(esc(line) for line in git_["dirty"]))
        add("</div></div>")

    add('<h2>Plan</h2><div class="card">')
    add(f'<div>{done_tasks} of {total_tasks} done <span class="note">({pct}%)</span></div>')
    add(f'<div class="bar"><i style="width:{pct}%"></i></div>')
    add("</div>")

    if open_tasks:
        add('<div class="card"><table><tr><th>#</th><th>Task</th><th>State</th></tr>')
        for task in open_tasks[:14]:
            cls = "warn" if task["status"] in {"blocked", "deferred"} else "mute"
            add(
                f'<tr><td class="mono">{esc(task["id"])}</td>'
                f"<td>{esc(task['title'][:110])}</td>"
                f"<td>{pill(task['status'], cls)}</td></tr>"
            )
        add("</table></div>")

    add('<h2>Nightly probe</h2><div class="card">')
    if not probe.get("available"):
        add(f'<div class="note">{esc(probe.get("error", "unavailable"))}</div>')
    else:
        add(f'<div class="note">checked {esc(probe["generated_at"])}</div><div class="grid">')
        for key in ("ok", "failed", "dead", "gated", "unknown"):
            if key in probe["tally"]:
                cls = "bad" if key in {"failed", "dead"} else "good" if key == "ok" else "warn"
                add(
                    f'<div class="stat"><b>{esc(probe["tally"][key])}</b>'
                    f"<span>{pill(key, cls)}</span></div>"
                )
        add("</div>")
        if probe["failed"]:
            add("<table><tr><th>Source</th><th>URL</th></tr>")
            for item in probe["failed"][:10]:
                add(
                    f"<tr><td>{esc(item['title'] or item['id'])}</td>"
                    f'<td class="mono trunc">{esc(item["url"])}</td></tr>'
                )
            add("</table>")
    add("</div>")

    add('<h2>Catalog</h2><div class="card"><div class="grid">')
    for status, count in sorted(sources["by_licence"].items(), key=lambda kv: -kv[1]):
        cls = "good" if status == "open" else "warn" if status == "restricted" else "bad"
        add(f'<div class="stat"><b>{esc(count)}</b><span>{pill(status, cls)}</span></div>')
    add("</div>")
    if sources["searchable"]:
        add('<div class="note" style="margin-top:10px">searchable:</div>')
        add('<ul class="note">')
        for item in sources["searchable"]:
            add(f'<li class="mono">{esc(item["id"])} · {esc(item["licence"])}</li>')
        add("</ul>")
    if sources["broken"]:
        add('<div class="note" style="margin-top:10px">unreadable manifests:</div>')
        add('<ul class="note">')
        for item in sources["broken"]:
            add(f"<li>{esc(item)}</li>")
        add("</ul>")
    add("</div>")

    add('<h2>Adapters</h2><div class="card"><table><tr><th>Module</th><th>What it does</th></tr>')
    for adapter in data["adapters"]:
        doc = adapter["doc"]
        summary = doc.split(":", 1)[-1].strip() if ":" in doc else doc
        add(
            f'<tr><td class="mono">{esc(adapter["module"])}</td>'
            f'<td class="note">{esc(summary[:120])}</td></tr>'
        )
    add("</table></div>")

    add('<h2>Recent commits</h2><div class="card"><table>')
    for commit in git_["commits"]:
        add(
            f'<tr><td class="mono">{esc(commit["hash"])}</td>'
            f'<td class="trunc">{esc(commit["subject"])}</td></tr>'
        )
    add("</table></div>")

    if git_["branches"]:
        add(
            '<h2>Branches</h2><div class="card"><table><tr><th>Name</th><th>State</th><th>Tip</th></tr>'
        )
        for branch in git_["branches"][:12]:
            add(
                f'<tr><td class="mono">{esc(branch["name"])}</td>'
                f'<td class="note">{esc(branch["track"] or "local only")}</td>'
                f'<td class="trunc">{esc(branch["subject"])}</td></tr>'
            )
        add("</table></div>")

    add("</div></body></html>")
    return "".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render the repo status page.")
    parser.add_argument("--out", default=str(ROOT / "site" / "status.html"))
    parser.add_argument("--json", action="store_true", help="print data as JSON")
    parser.add_argument("--fast", action="store_true", help="skip pytest and guardrails")
    args = parser.parse_args(argv)

    data = collect(fast=args.fast)
    if args.json:
        json.dump(data, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(data), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
