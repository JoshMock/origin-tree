# Run an orchestrated agent session (Bernstein)

[Bernstein](https://docs.bernstein.run/en/latest/) is a scheduler that sits over a CLI agent:
you give it a goal, it splits the work, gives each task its own git worktree, and runs a
quality gate before the result merges. This page covers running it against this repo.

**This is an experiment.** Nothing here is required to contribute, `bernstein.yaml` is
tracked so the setup is reviewable, and whether it replaces the chat-driven workflow is
undecided. The two gates in `AGENTS.md` are still the gates, whoever wrote the diff.

## Install

```bash
uv tool install bernstein
bernstein doctor
```

`doctor` reports which agent CLI it can see. This repo's config pins `cli: hermes`, and the
`hermes` adapter shells out to `hermes --oneshot=<prompt>` — the same agent the chat-driven
workflow drives, which is the point: the experiment changes the orchestration, not the
model. Any other adapter name in the [adapter list](https://docs.bernstein.run/en/latest/)
works too, and `bernstein agents discover` names the ones it finds installed.

## What `bernstein init` wrote, and what is tracked

| Path | Tracked | What it is |
|---|---|---|
| `bernstein.yaml` | yes | The project config: adapter, constraints, context files, quality gates |
| `.sdd/` | no — ignored | Workspace runtime state: `config.yaml` (port, worker count, default model), plan files, run artefacts |
| `templates/` | no — ignored | The tool's bundled role prompts, copied in so they can be edited per project |

`templates/` is ignored because nothing reads the copy while it is absent —
`get_templates_dir()` falls back to the prompts inside the installed package — and the
vendored tree carries Python that the ruff-format guardrail rejects. Commit a file from it
once you have edited that role, with `git add -f templates/roles/<role>.md`: the path is
ignored, so a plain `git add` skips it silently.

`.sdd/config.yaml` is local, so it is where your own numbers go: `default_model`,
`max_workers`, `server_port`. It arrives as `default_model: sonnet`, which is what a plan
prints unless you change it; under the `hermes` adapter the field is display only, because
the model that answers is the one Hermes is configured with.

## Run

```bash
bernstein --plan-only -g "Add a unit test for the place resolver"   # plan, spawn nothing
bernstein -g "Add a unit test for the place resolver"                # run it
```

`--plan-only` parses the config, splits the goal and writes the task graph to
`.sdd/runtime/plans/` without spawning an agent, so it is the cheap way to check that a
change to `bernstein.yaml` still parses. `bernstein status`, `bernstein ps` and
`bernstein logs` watch a run; `bernstein cost` and `bernstein recap` report on one.

Use `--approval pr` for real work:

```bash
bernstein -g "..." --approval pr
```

`--approval auto` lets it merge, `review` stops for a look, and `pr` opens a pull request.
`pr` is the one that matches this repo: a person decides what lands on `main`.

It governs what the orchestrator does with a *finished* task, not what the agent does
while it works: the hermes adapter drives `hermes --oneshot`, and Hermes's one-shot mode
runs with approvals auto-bypassed (`bernstein.adapters.hermes.HermesAdapter`, bernstein
3.24.1). So an orchestrated agent edits without asking. The `constraints` in
`bernstein.yaml` and the janitor gate are what stand between it and an unreviewed change,
which is the reason both exist here.

**`bernstein.yaml` deliberately carries no `goal`.** A goal belongs to a run. Run bare
`bernstein` with no `-g` and it stops on `Seed file must contain a non-empty 'goal'
string.` — pass `-g`, or uncomment a standing `goal:` in the file if you want a default.

## What the janitor runs

`quality_gates.test_command` in `bernstein.yaml` names the repo's own gate:

```yaml
quality_gates:
  lint: false
  tests: true
  test_command: "uv run python scripts/checks.py --full"
  run_config: true
```

`lint: false` because `scripts/checks.py --full` already runs ruff, pytest, the dependency
audit and the invariant checks — the same suite the pre-push hook runs. The default 120 s
timeout holds: the full suite measures at about 35 s on a clean checkout. `run_config`
stays on because an edit to `bernstein.yaml` edits the orchestrator's own guardrails.

**This command is the `tests` gate's fallback, not the only thing the gate runs.** Bernstein
3.24.1 maps a change to the tests that cover it and, when every changed file maps, runs
`uv run pytest <those files> -x -q` instead of `test_command`; it runs the configured
command only when that mapping fails open. The `tests` gate also fires only on a change
that touches Python. So a task that lands here has passed the repo's full gate on the
fallback path, and on the mapped path has passed the tests for what it changed — not
necessarily the invariant checks, ruff or the dependency audit. Pinning the full command
needs an explicit `pipeline:` step carrying `command_override:`, which duplicates
Bernstein's default pipeline; that is the repo owner's call, not this page's.

The gap it leaves is smaller than it looks, because the hooks still fire. Each task runs in
a git worktree of this repo, `core.hooksPath` is set in the shared config (not per worktree),
and the path is relative to each worktree's root — so an agent that commits inside its own
worktree runs the same `.githooks/pre-commit` and `.githooks/pre-push` a human does, and the
review protocol's commit-msg check applies to it too. Bernstein's own gate is the second
pass over that work, not the only one.

Those worktrees are why `worktree_setup` is configured: each one symlinks `.venv` from the
checkout and then runs `uv sync` in place, so the environment is shared rather than rebuilt
per task.

## What it does not replace

- **Gate 2.** An independent reviewer, by an agent that did not write the change, is still
  the judgement pass (`docs/how-to/contributor-review-protocol.md`). Bernstein's gate
  pipeline is gate 1 run somewhere else, and — per the caveat above — only the part of it
  the pipeline reaches.
- **Your decisions.** The spending cap (`budget:` in `bernstein.yaml`, as `bernstein init`
  wrote it), the model in `.sdd/config.yaml`, and any threshold in a prompt are yours.
  `AGENTS.md` says not to invent one, and that holds for a prompt as much as for code.
- **The contract in `AGENTS.md`.** It is listed under `context_files`, so the agents are
  told the rules, but a rule an agent is told and a rule a check enforces are different
  things — that is the whole reason `scripts/checks.py` exists.
