# Contributing

This file is the workflow for anyone changing code in this repo. It exists because
most of the failures in this repo are silent: a model with no table loses its rows
without an error, and an assertion without a source looks exactly like one with a
source. The rules below are the ones that bite when ignored.

## Enable the git hooks

A fresh clone has to enable the hooks once:

```bash
git config core.hooksPath .githooks
```

Without this, the commit-msg, pre-commit and pre-push hooks do not run, and the
review protocol is silently bypassed. `check_git_hooks_enabled`
(`scripts/checks/`) warns if the hooks are not enabled.

The hooks are:

- `.githooks/pre-commit` — runs the fast checks (invariants only, seconds, no
  network, no model).
- `.githooks/pre-push` — runs the full suite (ruff, pytest, the dependency audit,
  the demo idempotency check).
- `.githooks/commit-msg` — refuses a code change without a `Reviewed-by:` trailer
  naming the reviewer.

## The two review gates

Two gates, in order. Both are required; neither substitutes for the other.

### Gate 1: mechanical, automatic, unskippable

```bash
mise run check
```

This covers the invariants plus ruff, pytest, the dependency audit and the advisory
trope report. The git hooks run it: fast checks on commit, the full set on push. It
must be green. This is the part of a review a machine can do, so it is not left to
anyone's memory. It also runs on every pull request in `.github/workflows/checks.yml`,
so a reviewer sees the gate's verdict without trusting the author's local clone.

The dependency audit is hard: a known advisory blocks the push. A failed audit run
does too, and that includes a flaky network. Retry on a flake; never reach for
`--no-verify` to get past a failure you have not understood.

### Gate 2: judgement, by an agent that did not write the code

Fresh context finds what the author cannot. The reviewer applies fixes as it goes
and does not commit. The protocol:

1. **Requirements check.** Does the change do what the task said? Follow any issue,
   PR or plan reference to work out what it was for. Infer from the diff, comments
   and commit messages when there is no reference.
2. **Read the advisory findings** from gate 1's trope report and deal with each one.
3. **Cleanup pass.** Simplify and improve readability, reduce duplication, extract
   helpers into reusable utilities, apply the repo's conventions, check third-party
   libraries are used idiomatically, add docstrings where they earn their place. No
   new dependency without clear justification.
4. **Over-engineering pass.** Hunt complexity and report it as one line per finding:
   `<file>:L<line>: <tag> <what to cut>. <what replaces it>.` Tags: `delete:`,
   `stdlib:`, `native:`, `yagni:`, `shrink:`. End with `net: -<N> lines possible`,
   or `Lean already. Ship.` Correctness, security and performance findings belong in
   the cleanup pass, not this one.
5. **Re-run `mise run check`**, then report a short bulleted list of what
   changed and why.

The full protocol is in `docs/how-to/contributor-review-protocol.md`.

## The Reviewed-by commit trailer

The `commit-msg` hook refuses a code change without it:

```
Reviewed-by: <reviewer> (<how it was reviewed>)
```

Example:

```
feat: add NARA Catalog adapter

Searches the API v2 endpoint for archival descriptions that name the person.

Reviewed-by: qwen3.7-plus (delegated subagent review)
```

The hook only fires on code paths (`src/`, `tests/`, `scripts/`, `sources/`,
`joins/`, `pyproject.toml`, `uv.lock`). Docs-only commits do not carry the trailer.

`Reviewed-by: none` and `Reviewed-by: pending` are refused: they name no reviewer while
attesting that one looked. A `discovery/*` branch, where an automated run cannot delegate a
review, may instead carry `Review-owed: Gate 2`; the chained reviewer job replaces it with a
real `Reviewed-by:` when the review runs.

Do not add the trailer without running the review — the point of writing it by hand
is that someone can ask who reviewed this and why.

## Branch and merge hygiene

- **A branch merged into `main` is deleted, locally and remotely, in the session it
  is noticed.** Not kept "in case": the commits are on `main`, and a branch list
  where merged and live work look alike is a list nobody reads.
- **A squash-merged branch reads as unmerged.** Its commits are not ancestors of
  `main` even though its content is all on `main`, so `git merge-base --is-ancestor`
  says no and every ancestor-based command agrees with it. Confirm by checking the
  files themselves.
- **A branch checked out in a linked worktree cannot be deleted.** It shows as `+` in
  `git branch` and is listed by `git worktree list`; the worktree has to go first.
  Never remove a worktree holding uncommitted or unmerged state — report it and let
  Josh decide, because it may be salvageable work rather than leftovers.
- **`origin/probe` is not a feature branch.** It is an orphan with no merge base
  against `main`, force-pushed nightly by the probe Action. "Merged to main" does not
  apply to it.

## What each quality gate asserts

The quality gates are in `scripts/checks/`. Each check names the fix when it fails. A rule
about a manifest is declared on the Pydantic models in `src/genealogy/manifest.py`; the gate
runs the model that carries its rule and reports the model's error.

| Check | What it asserts |
|---|---|
| `check_tables_registered` | Every Pydantic model in `models.py` is registered in `TABLES`, and the table name is the snake_case of the class name. An unregistered model has no table, and the insert path iterates `TABLES`, so its rows vanish with no error. |
| `check_manifests_declare_licence` | Every source manifest declares `licence.status` (`open` / `restricted` / `needs-check`). The catalog records why a source is unusable rather than pretending it does not exist. |
| `check_recipes_propose_candidates` | Every join recipe declares a `strategy` and `output: candidate`. A recipe that emits a merged identity directly breaks the rule that a machine proposes and a person decides. |
| `check_no_hardcoded_endpoints` | Source endpoints live in manifests, never in code. Adding a source must be a data change. A URL in a module is where that stops being true. |
| `check_parameterized_sql` | SQL is parameterized; never an f-string or `.format()` unless marked with `# SQL_SCHEMA_IDENTIFIERS:`. Injection, and it hides the query from review. |
| `check_print_discipline` | Library modules return values; only `cli.py` prints. A caller (the CLI, a report renderer, a test) owns the format. A stray `print` corrupts piped output. |
| `check_modules_have_tests` | Every module has `tests/test_<module>.py`, or is in `NO_TEST_ALLOWED` with a reason. The next change to a module should not have to hunt for its tests. |
| `check_tests_assert_something` | Every test module asserts something (an `assert`, `pytest.raises`, `pytest.fail`, or `pytest.warns`). A test that asserts nothing passes forever and protects nothing. |
| `check_git_hooks_enabled` | `git config core.hooksPath .githooks` is set. Without it, the commit-msg, pre-commit and pre-push hooks do not run, and the review protocol is silently bypassed. |
| `check_manifests_well_formed` | Every manifest declares `id`, `title`, `kind`, `provider`, `acquisition.method`, `acquisition.urls`, `licence`, and its `id` is unique. A manifest missing `acquisition.urls` is invisible to the nightly probe, so a dead source keeps a healthy badge. |
| `check_readme_matches_cli` | Every subcommand in `genealogy --help` appears in README.md and docs/. "README reflects repo state" is a rule only a script can keep. Catalog counts are deliberately unchecked: the hub registry index is the authoritative count. |
| `check_date_precision_vocabulary` | Every `date_precision` the GEDCOM parser can emit (`dates.PRECISIONS`) is listed in the schema reference's event table. A value added to the code and not the doc is a claim nobody can look up. |
| `check_docs_site` | Every page under `docs/` is listed in `mkdocs.yml`'s `nav`, and `mkdocs build --strict` succeeds. MkDocs builds a page absent from the nav and logs it at INFO level, so a page can be published but unreachable. |
| `check_search_blocks_declare_contract` | A manifest with a `search:` block declares `url`, `params`, `results_path`, `record_kind`, `fields` (`record_key`, `title`, and a link), and uses only the placeholders the engine substitutes. A missing key is a `KeyError` after the network request; an unfilled placeholder is sent literally and the API answers zero results. |
| `check_manifest_references_exist` | Every `sources/…yaml` or `joins/…yaml` path a module or docstring names exists. An adapter's default manifest is a claim about the repo; a rename leaves it false until the first invocation. |
| `check_ingest_is_idempotent_and_reports_reproduce` | Ingesting the same GEDCOM twice leaves row counts and person ids unchanged, and the committed `demo/report.md` and `.html` match a fresh render byte for byte. A double ingest that duplicates rows, or an artifact describing an older repo, passes every other check because nothing else re-runs a pipeline and looks. |
| `check_report_render_budget` | The demo report renders inside a stated ceiling (2.0s per render, against a measured 0.43s baseline). |
| `check_mention_predicates_render` | A manifest's `mention_predicate` must be one the report can label. A predicate the renderer has no label for still prints, so the failure is quiet. |
| `check_review_claims_trace_to_subject` | Every claim in a review file is about the person the file names. A reader can quote a page perfectly and still attach the sentence to the wrong person. |
| `check_ai_tropes` | Advisory, never fatal. Reports AI writing habits in the pending change (curly quotes, en/em dashes, ellipsis, arrows, non-breaking space, leftover TODO/FIXME/XXX markers, section divider comments). |
| `check:dependency-audit` | The locked dependency set has no known advisories. Hard check: a known advisory blocks the push. |
| `check:ruff-check` / `check:ruff-format` | Ruff lint and format pass. |
| `check:pytest` | The test suite passes. |

## The one non-negotiable

**Every derived claim traces back to the source record it came from.** A change that
loses a provenance link, or invents one, is a correctness bug — not a style
question. `genealogy person <id>` must be able to show, for every line it prints,
which source record asserted it.

## Rules no check can enforce

- **A provider's terms govern over its observed behaviour.** A manifest's `licence`,
  `licence.note`, `auth` and `acquisition.note` record what the provider documents,
  never what a request happened to get away with.
- **Never invent a number.** Thresholds, confidence values, date windows, sample
  sizes and anything customer-facing are Josh's decisions. If a task needs one, stop
  and ask.
- **`Person` and `Event` stay derived.** Neither carries a `source_id`. Provenance
  goes through `Assertion`, always.
- **A candidate is not a link.** Machine output proposes; a person decides.
- **README stays current.** Any change that alters what the repo does updates
  README.md in the same commit.
- **A branch merged into `main` is deleted in the session it is noticed.**

## Where to go next

- `docs/explanation/` — understanding-oriented discussion of how the system works.
- `docs/how-to/` — contributor recipes for specific tasks.
- `AGENTS.md` — the full contract for anyone changing code here.
- `README.md` — what the repo does and how to use it.
