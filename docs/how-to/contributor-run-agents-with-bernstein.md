# Run agents with Bernstein

[Bernstein](https://docs.bernstein.run/en/latest/) is an orchestrator for CLI coding
agents: it breaks a goal into tasks, runs each agent in its own git worktree, gates what
they produce, and merges the verified work. It has no model of its own — it drives agents
you have installed.

Origin Tree ships a Bernstein config in the repo root (`bernstein.yaml`), wired so that
the janitor's test gate is this repo's own gate, `scripts/checks.py --full`. The
intention is that agent output that would fail Gate 1 cannot land.

This page covers getting it running. It does not cover the review protocol itself — see
[Review a change](contributor-review-protocol.md) for that.

## Prerequisites

1. Bernstein itself. Python 3.12+, and `uv`:

   ```bash
   uv tool install bernstein
   ```

   If `bernstein --version` says the command is not found, put the tool bin directory on
   your `PATH`: `export PATH="$HOME/.local/bin:$PATH"`.

2. **A CLI coding agent, installed and logged in.** Bernstein orchestrates other tools;
   without one there is nothing to spawn. The committed config pins `cli: hermes`, because
   that is the agent this repo's workflow already uses. Bernstein also ships adapters for
   `claude`, `codex`, `gemini`, `aider` and about 40 more; change the `cli:` key to switch.

   ```bash
   hermes --version   # the pinned adapter's binary must be on PATH
   ```

3. Confirm the machine can actually run anything:

   ```bash
   bernstein doctor
   ```

   `bernstein doctor` only probes `claude`, `codex` and `gemini`, so its `Adapter:` rows and
   `Ready to run` stay red on a machine running `hermes` — that is a gap in the doctor, not a
   fault in this repo or the config. The signal that matters is `bernstein --dry-run`: it
   plans without spawning, and a clean plan means the adapter resolved.

## What the committed config does

- **`bernstein.yaml`** — the project config. `cli: hermes` pins the installed agent rather
  than letting `auto` pick; `internal_llm_provider: none` schedules deterministically with no
  provider key and no spend. `quality_gates.test_command` is
  `uv run python scripts/checks.py --full`, so the janitor runs the same suite the git hooks
  run. `constraints` are passed verbatim to every agent and restate AGENTS.md's hard rules.
  The Hermes adapter runs with approvals auto-bypassed (`DangerousMode.ALWAYS_ON`), so those
  constraints and AGENTS.md are the only thing standing between an agent and an unapproved
  change — treat a run as unattended.
- **`.sdd/`** — the workspace `bernstein init` creates: run state (PIDs, logs, WAL), the
  optional HMAC-SHA256 audit chain and machine-local defaults. Gitignored in full, because
  all of it is generated and machine-local. `bernstein` creates it on first run.
- **`/templates/`** — Bernstein's upstream role, plan and prompt templates, copied in by
  `bernstein init` so a project can edit them. Gitignored here: `bernstein` falls back to
  its packaged copies, so a fresh clone works without them. Commit them if this repo ever
  edits its own role prompts.

## Running a goal

1. **Set a budget first.** Bernstein caps nothing until `budget:` is set in
   `bernstein.yaml`, and every run spends real money on whichever account the agent is
   logged into. The value is deliberately left unset in the committed file.

2. **Smoke test.** The committed `goal:` is a read-only one — it runs the guardrails and
   reports, and changes no files. Use it to prove the harness works before spending:

   ```bash
   bernstein -g "Report only: run \`uv run python scripts/checks.py --full\` and summarise the result. Change no files."
   ```

3. **A real goal.** Tasks for this repo come from the plan in `llm-wiki/genealogy/plan/`
   and from GitHub issues, so pass the task inline rather than editing `goal:`. With
   `internal_llm_provider: none`, Bernstein does not decompose a goal into tasks itself —
   `--dry-run` on a bare goal reports "No open tasks found in backlog". Write the plan as a
   file and run it, or put tasks in `.sdd/backlog/open/`:

   ```bash
   bernstein run plan.yaml          # execute a plan file (stages + steps)
   bernstein --dry-run -g "..."     # confirm the plan without spawning
   ```

4. **Read the result.** `bernstein recap` summarises tasks, pass/fail and spend;
   `bernstein cost` breaks spend down by model and task; `bernstein live` is a terminal
   dashboard; `bernstein stop` ends a run gracefully.

An agent works in a git worktree with `.venv` symlinked from the main checkout and
`uv sync` run inside it, so a task starts with the same environment the hooks use.

## Where this meets the review protocol

Gate 1 — the mechanical half — is wired: the janitor's test command is
`scripts/checks.py --full`, the same suite `.githooks/pre-push` runs.

Gate 2 — the judgement half, an independent reviewer plus a `Reviewed-by:` trailer in the
commit message — is **not** wired to Bernstein. Bernstein has a reviewer role and a
`templates/review/` set of review passes, and whether one of those can stand in for the
delegated review this repo requires today is an open question. Until it is answered,
review agent-authored changes exactly as any other change: see
[Review a change](contributor-review-protocol.md).

## Known gaps

- `bernstein doctor` reports `Ready to run: no` even though the pinned `hermes` adapter
  resolves, because the doctor only probes `claude`, `codex` and `gemini`. Confirm readiness
  with `bernstein --dry-run` instead.
- The Hermes adapter spawns with approvals auto-bypassed. Nothing in Bernstein's gate asks a
  human before an agent edits a file; the git hooks and the review protocol are what do.
- `git config core.hooksPath .githooks` still has to be set on a clone. Bernstein runs
  the checks itself, but the hooks are what catch a change made without it.
