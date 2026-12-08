# Working in this repo (agents, read this first)

This file is the contract for anyone — human or agent — changing code here. It exists
because most of the failures in this repo are silent: a model with no table loses its
rows without an error, and an assertion without a source looks exactly like one with a
source. The rules below are the ones that bite when ignored.

## The one non-negotiable

**Every derived claim traces back to the source record it came from.** A change that
loses a provenance link, or invents one, is a correctness bug — not a style question.
`genealogy person <id>` must be able to show, for every line it prints, which source
record asserted it.

## Invariants, each enforced by a check

Run `mise run check:fast` before you commit. The git hooks run it for you
(`.githooks/pre-commit` is fast; `.githooks/pre-push` runs the whole `mise run check`
suite) — but a fresh clone has to enable them once with
`git config core.hooksPath .githooks`. Do not use `--no-verify` to get past a failure
you have not understood.

| Rule | Why it exists |
|---|---|
| A new model **must** be registered in `TABLES` in `models.py`, and the table name must be the snake_case of the class name | An unregistered model has no table, and the insert path iterates `TABLES`, so its rows vanish with no error |
| Source endpoints and property maps live in `sources/*.yaml`, never in code | Adding a source must be a data change. A URL in a module is where that stops being true |
| Every source manifest declares `licence.status` (`open` / `restricted` / `needs-check`) | The catalog records why a source is unusable rather than pretending it does not exist |
| Every join recipe declares a `strategy` and `output: candidate` | A recipe that emits a merged identity directly breaks the rule that a machine proposes and a person decides |
| Library modules return values; only `cli.py` prints | A caller (the CLI, a report renderer, a test) owns the format. A stray `print` corrupts piped output |
| SQL is parameterized; never an f-string or `.format()` | Injection, and it hides the query from review |
| Every module has `tests/test_<module>.py`, or is in `NO_TEST_ALLOWED` with a reason | The next change to a module should not have to hunt for its tests |
| Every test module asserts something (an `assert`, `pytest.raises`, `pytest.fail`, or `pytest.warns`) | A test that asserts nothing passes forever and protects nothing |
| `git config core.hooksPath .githooks` is set on every clone | Without it, the commit-msg, pre-commit and pre-push hooks do not run, and the review protocol is silently bypassed |
| Every manifest declares `id`, `title`, `kind`, `provider`, `acquisition.method`, `acquisition.urls`, `licence`, and its `id` is unique | A manifest missing `acquisition.urls` is invisible to the nightly probe, so a dead source keeps a healthy badge. `urls: []` is legal only with an `acquisition.note` explaining why nothing is checkable. Each URL entry is a mapping with `url` and a `type` from the closed set (`api`, `query_endpoint`, `download`, `landing_page`) |
| A manifest's `id` equals its filename: hyphens in the file, underscores in the id | The CLI addresses a source by id and a reader finds the file by name; when the two disagree, a lookup by id does not find the manifest that carries it |
| A newly added `needs-check` manifest quotes its licence or states that the provider publishes none | `needs-check` means a person must look before the source is trusted, and a note that only paraphrases gives that person nothing to check against. The rule applies to manifests a branch adds, not the forty already catalogued |
| A manifest a branch adds that declares `method: scrape` must not quote terms forbidding harvesting | `licence` records what may be done with a source and `method` says how this project reaches it, so the two can contradict each other while every URL still answers. Only manifests a branch adds are held to it, and only the note the manifest carries is read |
| A manifest that declares `method: api` declares a machine interface — an `api`/`query_endpoint` URL, or a `search:` block that declares a `url` | `method` says how the data is reached and a URL's `type` says what answers; `method: api` beside a source nothing can query wears a true 200 badge for a capability that is false. Checked on every manifest, because a false `api` is a false claim wherever it sits |
| A manifest declares at most one queryable URL (`api` or `query_endpoint`) | `query_url()` is what an adapter asks for its endpoint, and with two candidates the answer would be decided by list order — how the OHM manifest's second `api` URL slipped past review once already |
| A declared URL is a bare endpoint, never a template | The probe sends a bare request and a parameterised URL answers 400. On a `landing_page`, `download` or `api` URL that 400 is a wrong URL and demotes; only a URL typed `query_endpoint` is recorded `unchecked` and its source `unknown` — honest, but never a green badge, so the type has to be earned by a live check (bare 400, real query 200), not guessed |
| Every subcommand in `genealogy --help` appears in README.md or `docs/` | "Docs reflect repo state" is a rule only a script can keep; a command with no page is a feature nobody can find |
| Every `date_precision` the GEDCOM parser can emit is listed in the schema reference | The vocabulary lives in `dates.PRECISIONS` and is repeated for readers in `docs/reference/schema-reference.md`; a value added to one and not the other is a claim nobody can look up |
| Every page under `docs/` is named in `mkdocs.yml`'s `nav` | MkDocs builds a page absent from the nav without complaint, so the page is published but unreachable from the site; `check_docs_site` reads the nav and runs `mkdocs build --strict` |
| README.md and `docs/` state no catalog counts | The hub's published registry index is the authority for counts; a sentence in this repo duplicates it and goes stale on the next discovery run |
| A manifest with a `search:` block declares `url`, `params`, `results_path`, `record_kind`, `fields` (`record_key`, `title`, and a link), and uses only the placeholders the engine substitutes | A missing key is a `KeyError` after the network request; an unfilled placeholder is sent literally and the API answers zero results, which reads as "no mentions" |
| Every `sources/…yaml` or `joins/…yaml` path a module or docstring names exists | An adapter's default manifest is a claim about the repo; a rename leaves it false until the first invocation |
| Ingesting the same GEDCOM twice leaves row counts and person ids unchanged, and the committed `demo/report.md` and `.html` match a fresh render byte for byte | A double ingest that duplicates rows, or an artifact describing an older repo, passes every other check because nothing else re-runs a pipeline and looks |

## Rules no check can enforce, so hold yourself to them

- **Manifest rules are declared, not hand-coded.** A rule about a manifest belongs on the
  Pydantic model in `src/genealogy/manifest.py` — a field carries its type and a cross-field rule
  is a validator — so a check runs the model instead of re-implementing the rule and a failure
  reads like a type error. `check_manifests_declare_a_machine_interface` is the worked example;
  every manifest rule now runs a model, and a gate keeps only its scope and its message.
- **A provider's terms govern over its observed behaviour.** A manifest's `licence`, `licence.note`,
  `auth` and `acquisition.note` record what the provider **documents**, never what a request happened
  to get away with. An endpoint that answered a keyless query is not evidence that access is granted;
  a page that loads without a login is not evidence that reading it is permitted. Where the two
  disagree, take the stricter reading and keep the manifest as the terms state it — record the
  observation as an observation, and never let it widen what the entry claims it may do or narrow what
  it admits it may not. The catalog exists to say truthfully what may be done with each source: if it
  treated a successful request as permission it would be a workaround with a metadata layer on top,
  and every `restricted` entry already in it would become a lie of omission. Licensing questions at
  that boundary are hand work, not a probe's business.
- **A candidate is not a link.** Machine output proposes (`match_candidate` for people,
  `place_candidate` for places); a person decides (`person_link` / `place_link`, via
  `genealogy decide … accept --source-id …` or `genealogy decide-place … accept
  --source-id …`). Never write a link from matching code, and never make accepting one
  implicit. The two candidate tables are not one generalised table on purpose: they
  carry different columns, and generalising means rewriting the shipped person path.
  Generalise when a third entity kind needs candidates, not before.
- **What a row is known *as* belongs in an identifier, not in an assertion.** A place
  states its QID or OHM element in `place_identifier`, the way a person states its
  Wikidata item in `person_identifier`. Reading an id back out of an assertion is a
  provenance dance with no reason to exist.
- **Never invent a number.** Thresholds, confidence values, date windows, sample sizes
  and anything customer-facing are Josh's decisions. If a task needs one, stop and ask,
  and say what you would need it for. Do not pick a plausible default and move on.
- **`Person` and `Event` stay derived.** Neither carries a `source_id`. Provenance goes
  through `Assertion`, always. Adding a source pointer to either breaks multi-source
  merging.
- **Evidence is mandatory.** `MatchCandidate.evidence` is NOT NULL on purpose: a proposal
  that cannot say why it exists must not be storable.
- **One decision per source of truth.** The plan and architecture live in the wiki repo
  (`llm-wiki/genealogy/`), not here. Do not restate them here, and do not change
  architecture in this repo without Josh.
- **The docs stay current.** Any change that alters what the repo does — a new command,
  a new source, a new invariant, a completed milestone — updates the affected page under
  `docs/` in the same commit, and `README.md` only where the landing page states it. The
  README is the first thing a stranger reads; `docs/index.md` is where the detail lives.
  A stale page is a wrong page, and it is worse than no page because it is trusted.
- **A comment earns its place or it goes.** State what the code cannot — a non-obvious
  reason, a trap, a source's terms. If reading the change already answers it, delete it.
  Two lines is the ceiling, not the target.
- **Every check runs in CI.** `.github/workflows/checks.yml` runs one job per gate
  (`mise run check:<name>`) on every pull request. When you add a check, add its mise task
  and its matrix entry in the same commit. A check that runs only on a local clone is a
  check a pull request can pass without ever running.
- **A branch merged into `main` is deleted, locally and remotely, in the session it is
  noticed.** Not kept "in case": the commits are on `main`, and a branch list where merged
  and live work look alike is a list nobody reads. Two traps, both of which have cost a
  session here:
  - **A squash-merged branch reads as unmerged.** Its commits are not ancestors of `main`
    even though its content is all on `main`, so `git merge-base --is-ancestor` says no and
    every ancestor-based command agrees with it. Confirm by checking the files themselves.
  - **A branch checked out in a linked worktree cannot be deleted.** It shows as `+` in
    `git branch` and is listed by `git worktree list`; the worktree has to go first. Never
    remove a worktree holding uncommitted or unmerged state - report it and let Josh
    decide, because it may be salvageable work rather than leftovers. A branch held open
    that way is a **known exception to this rule, not an oversight**: it stays until Josh
    rules on the worktree, and it is named in the report that asks him. A merged branch
    with a clean worktree, or no worktree at all, is deleted the same session.
  - `origin/probe` is not a feature branch: it is an orphan with no merge base against
    `main`, force-pushed nightly by the probe Action. "Merged to main" does not apply to it.

## Review before you push

Two gates, in order. Both are required; neither substitutes for the other.

**Gate 1 — mechanical, automatic, unskippable.** `mise run check`
covers the invariants above plus ruff, pytest, the dependency audit and the advisory
trope report. The git hooks run it: fast checks on commit, the full set on push. It must
be green. This is the part of a review a machine can do, so it is not left to anyone's
memory. The same command runs in `.github/workflows/checks.yml` on every pull request, so
the gate cannot be skipped by not having the hooks installed.

The **dependency audit is hard**: a known advisory blocks the push. A *failed* audit run
does too, and that includes a flaky network. Josh's call, 2026-10-26: keep it, and retry
on a flake. So a non-zero audit is not a reason to weaken the check, and never a reason to
reach for `--no-verify` — re-run it, and only a second failure in a row is worth
investigating as a finding. Where `uvx` is absent entirely the audit warns instead of
failing, so the gate stays usable with no network at all.

**Gate 2 — judgement, by an agent that did not write the code.** Fresh context finds what
the author cannot. The reviewer applies fixes as it goes and **does not commit**. The
protocol, in order:

1. **Requirements check.** Does the change do what the task said? Follow any issue, PR or
   plan reference to work out what it was for. Infer from the diff, comments and commit
   messages when there is no reference.
2. **Read the advisory findings** from gate 1's trope report and deal with each one.
3. **Cleanup pass.** Simplify and improve readability, reduce duplication, extract helpers
   into reusable utilities, apply this file's conventions, check third-party libraries are
   used idiomatically, add docstrings where they earn their place. No new dependency
   without clear justification.
4. **Over-engineering pass.** Hunt complexity and report it as one line per finding:
   `<file>:L<line>: <tag> <what to cut>. <what replaces it>.` Tags: `delete:` dead code or
   speculative feature; `stdlib:` hand-rolled thing the standard library ships; `native:`
   code doing what the platform already does; `yagni:` abstraction with one implementation;
   `shrink:` same logic, fewer lines. End with `net: -<N> lines possible`, or
   `Lean already. Ship.` Correctness, security and performance findings belong in the
   cleanup pass, not this one.
5. **Re-run `mise run check`**, then report a short bulleted list of what changed
   and why.

Then attest it in the commit message — the `commit-msg` hook refuses a code change without
it:

```
Reviewed-by: <reviewer> (<how it was reviewed>)
```

The brief to hand the reviewer:

```
You are an independent reviewer. You did NOT write this change. Review the diff and
improve it by editing the files. Do NOT commit.

The repo's non-negotiable: every derived claim must trace to the source record it came
from. Losing a provenance link is a correctness bug, not a style question.

Work in this order:
 1. Requirements check — does the change do what the task said? Follow any issue, PR or
    plan reference. Infer from the diff, comments and commit messages otherwise.
 2. Read the advisory trope findings from `mise run check:ai-tropes` and deal with
    each one.
 3. Cleanup pass — correctness and silent failure paths; consistency with the surrounding
    code (naming, layering, error reporting); maintainability and extensibility
    (duplicated logic, values that belong in a manifest, abstractions that will not
    survive a second source adapter); readability (names that lie, comments that restate
    the code); testing (tests that assert nothing, missing branches). Apply this repo's
    conventions from AGENTS.md. No new dependency without clear justification.
 4. Over-engineering pass — one line per finding:
    `<file>:L<line>: <tag> <what to cut>. <what replaces it>.`
    Tags: delete: / stdlib: / native: / yagni: / shrink:. End with `net: -<N> lines
    possible` or `Lean already. Ship.` Complexity only — correctness, security and
    performance belong in the cleanup pass.

Also find quality gates that are missing: a rule this change relies on that no deterministic
check enforces. Add it to scripts/checks/ and describe it in AGENTS.md.

Do not restructure the architecture, rename public commands, add features, or invent any
number or threshold — flag those for the human instead. Finish by running
`mise run check`; it must pass. Report a short bulleted list of
what you changed and why, what you left alone, and what needs a human decision.
```

## Layout

- `src/genealogy/` — `models.py` (canonical schema), `schema.py` (DDL), `gedcom.py`,
  `ingest.py`, `wikidata.py` (adapters), `identity.py`, `links.py`, `query.py`, `cli.py`
- `sources/` — one manifest per source: endpoint, licence, property map
- `joins/` — join recipes, one directory per entity kind (`identity/`, `place/`); each recipe
  declares its strategy, and only a human decision creates a link
- `scripts/checks/` — the deterministic quality gates
- `tests/` — one file per module, plus `test_golden_path.py` for end-to-end provenance
- `docs/` — the documentation set: `index.md` as the front door, `tutorials/` and
  `how-to/` for tasks, `reference/` for commands, schema and formats, `explanation/`
  for design reasoning, and `CONTRIBUTING.md` for the review workflow. A change that
  alters what the repo does updates the page it invalidates in the same commit.

## Who decides what

Josh owns the wedge, the canonical schema, identity-resolution thresholds, anything
customer-facing, and every number in a proposal. Agents implement agreed work, propose
options with tradeoffs, and flag rather than assume.
