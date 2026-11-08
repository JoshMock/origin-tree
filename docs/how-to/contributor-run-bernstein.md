# Run an orchestrated agent session (Bernstein)

[Bernstein](https://docs.bernstein.run/en/latest/) is a scheduler that sits over a CLI agent:
you give it a task (or a plan file — why a bare goal is not split into several is below), it
gives each task its own git worktree, and runs a quality gate before the result lands. This page
covers running it against this repo.

**This is an experiment.** Nothing here is required to contribute, `bernstein.yaml` is
tracked so the setup is reviewable, and whether it replaces the chat-driven workflow is
undecided. The two gates in `AGENTS.md` are still the gates, whoever wrote the diff.

**The agent under it is [Pi](https://pi.dev), not Hermes**, so this compares a different agent
*and* a different orchestration against the chat-driven workflow rather than the orchestration
alone. The first version of this config pinned `cli: hermes` for exactly that reason — same
agent, so the difference measured was the scheduler — and it stays a one-line change back.

## Install

```bash
uv tool install bernstein
bernstein doctor
```

`doctor` reports which agent CLI it can see. This repo's config pins `cli: pi`, and `pi` is not
one of the three CLIs `doctor` probes, so its readiness row says nothing useful about this
setup — check the binary yourself with `pi --version`, and treat `--plan-only` as the real
signal that the config still parses.

Pi is npm-distributed and needs Node 22.19 or newer. Upstream's installer pins its
dependencies; npm does not:

```bash
curl -fsSL https://pi.dev/install.sh | sh
npm install -g --ignore-scripts @earendil-works/pi-coding-agent
```

Bernstein's adapter contract still names the older package, `@mariozechner/pi-coding-agent`;
what the adapter calls is a `pi` binary on `PATH`, and either install provides one. Pi also
needs a model before a run: `pi auth login <provider>` connects a subscription or key, and the
adapter forwards `PI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `OPENROUTER_API_KEY`
for the key-based route.

The adapter spawns `pi --no-extensions [--model <model>] <prompt>`. `--no-extensions` is the
isolation that matters here: without it every spawned agent would load the operator's own Pi
extensions, and the MCP servers they add, into a run Bernstein never configured them for.

## What `bernstein init` wrote, and what is tracked

| Path | Tracked | What it is |
|---|---|---|
| `bernstein.yaml` | yes | The project config: adapter, constraints, context files, quality gates |
| `.sdd/` | no — ignored | Workspace runtime state: `config.yaml` (port, worker count, default model), plan files, run artefacts — why the whole directory, below |
| `templates/` | no — ignored | The tool's bundled role prompts, copied in so they can be edited per project |

`templates/` is ignored because nothing reads the copy while it is absent —
`get_templates_dir()` falls back to the prompts inside the installed package — and the
vendored tree carries Python that the ruff-format guardrail rejects. Commit a file from it
once you have edited that role, with `git add -f templates/roles/<role>.md`: the path is
ignored, so a plain `git add` skips it silently.

**Why `.sdd/` whole, and not just `.sdd/runtime/`.** `bernstein init` appends only
`.sdd/runtime/` to the root `.gitignore`, so the laxer setting is the tool's own default.
The authors' practice is the stricter one and it is explicit: Bernstein's own `.gitignore`
carries `.sdd/` under "Bernstein workspace state — .sdd must NEVER be committed to git (CI
enforced)". Its `AGENTS.md` generator is looser, describing `.sdd/` as "All runtime state"
while naming only `.sdd/runtime/` as never-commit — so the tool's own repo is the strictest
statement available, and init's default the laxest. This repo follows the former, because what is
inside that directory — the backlog, the decision log, the audit chain, and the auth token
written under `.sdd/runtime/` — is not a deliverable.

**Why a bare goal arrives as one task.** `internal_llm_provider: none` is the parser's own
default (`seed_config.py`: "default 'none' disables evolution/auto_decompose gracefully"),
written into `bernstein.yaml` so the spend behaviour is legible rather than implied. It is the
field that switches decomposition off, so the plan generated from a `-g` goal against this
config records `Total tasks | 1` — the goal as a single `manager` task, with no task graph.
Naming a provider turns decomposition and evolution back on and spends calls against it; it
stays `none` until the owner decides otherwise.

`.sdd/config.yaml` is local, so it is where your own numbers go: `default_model`,
`max_workers`, `server_port`. It arrives as `default_model: sonnet`, and under the `pi` adapter
that value is passed through — the adapter adds `--model <value>` whenever it is not `auto`, so
this field decides which model answers. Pi matches a model id exactly or fuzzily and prefers a
provider that has credentials; if several stay ambiguous it asks for `--provider`, which is a
question no unattended run can answer, so a bare name that resolves several ways is worth
qualifying as `provider/id`.

## Run

```bash
bernstein --plan-only -g "Add a unit test for the place resolver"   # plan, spawn nothing
bernstein -g "Add a unit test for the place resolver"                # run it
```

`--plan-only` parses the config, writes the plan to `.sdd/runtime/plans/` and spawns no agent,
so it is the cheap way to check that a change to `bernstein.yaml` still parses. A plan is local
and deterministic — with `internal_llm_provider: none` it carries the goal as a single task
rather than a task graph — and it records the adapter it routed to, so the plan file is where
`cli: pi` shows up. `bernstein status`, `bernstein ps` and `bernstein logs` watch a run;
`bernstein cost` and `bernstein recap` report on one.

Use `--approval pr` for real work:

```bash
bernstein -g "..." --approval pr
```

`--approval auto` lets it merge, `review` stops for a look, and `pr` opens a pull request.
`pr` is the one that matches this repo: a person decides what lands on `main`.

It governs what the orchestrator does with a *finished* task, not what the agent does while it
works. Pi has no approval step to bypass: its security page states that it does not ask for
approval before every tool call, and that its tools run with the permissions of the account
that started it — project trust decides what loads, not what a tool call can reach, and it is
not a sandbox. So an orchestrated agent edits without asking, with your account's reach. The
`constraints` in `bernstein.yaml`, the hooks in each worktree and the janitor gate are what
stand between it and an unreviewed change, which is the reason all three exist here. If you
want a boundary rather than a review of the result, run Pi in a container or under a dedicated
account: Bernstein gives each task a worktree, not a sandbox.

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

**Why not a step per check.** Bernstein's pipeline step names are a closed set:
`VALID_GATE_NAMES` in `gate_pipeline.py` lists 25 built-in gates in 3.24.1, and a step may
only name one of them, varying `required`, `condition` (`always`, `python_changed`,
`tests_changed`, `any_changed`, `deps_changed`) and `command_override`. So "one step per
`scripts/checks.py` check" cannot be written in this file. `ruff` and `pytest` could each take
a built-in gate, but the repo's 18 fast checks and 2 full checks have no gate to sit on and
would still ride inside a single `command_override`. A gate's verdict is exit-code based either
way — the runner treats `returncode == 0` as the pass — so a bespoke script is not read worse
than ruff's machine output, and `checks.py` prints one verdict line per check
(`ok    <label>` / `FAIL  <label>` plus the detail), which is what an agent acting on the
failure needs. What a split would buy is per-gate attribution and the affected-tests fast path;
what it costs is a second definition of the check set standing beside the one `AGENTS.md` and
the pre-push hook point at.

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
