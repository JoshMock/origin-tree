# Run the review protocol before pushing

Two gates, in order. Both are required; neither substitutes for the other. Gate 1 is
mechanical and automatic. Gate 2 is judgement, by an agent that did not write the
code.

## Gate 1: mechanical, automatic, unskippable

```bash
uv run python -m scripts.checks --full
```

This covers the invariants plus ruff, pytest, the dependency audit and the advisory
trope report. The git hooks run it: fast checks on commit, the full set on push. It
must be green. This is the part of a review a machine can do, so it is not left to
anyone's memory.

The dependency audit is hard: a known advisory blocks the push. A failed audit run
does too, and that includes a flaky network. Retry on a flake; never reach for
`--no-verify`.

## Gate 2: judgement, by an agent that did not write the code

Fresh context finds what the author cannot. The reviewer applies fixes as it goes
and does not commit. The protocol, in order:

### 1. Requirements check

Does the change do what the task said? Follow any issue, PR or plan reference to
work out what it was for. Infer from the diff, comments and commit messages when
there is no reference.

### 2. Read the advisory findings

From gate 1's trope report and deal with each one. The trope report is advisory,
never fatal: an em dash in a comment is a style question, not a defect. But the
findings are worth reading.

### 3. Cleanup pass

Simplify and improve readability, reduce duplication, extract helpers into reusable
utilities, apply the repo's conventions, check third-party libraries are used
idiomatically, add docstrings where they earn their place. No new dependency without
clear justification.

### 4. Over-engineering pass

Hunt complexity and report it as one line per finding:

```
<file>:L<line>: <tag> <what to cut>. <what replaces it>.
```

Tags:
- `delete:` dead code or speculative feature
- `stdlib:` hand-rolled thing the standard library ships
- `native:` code doing what the platform already does
- `yagni:` abstraction with one implementation
- `shrink:` same logic, fewer lines

End with `net: -<N> lines possible`, or `Lean already. Ship.` Correctness, security
and performance findings belong in the cleanup pass, not this one.

### 5. Re-run the quality gates

```bash
uv run python -m scripts.checks --full
```

It must pass. Report a short bulleted list of what changed and why.

## Attest the review

Add the trailer to the commit message:

```
Reviewed-by: <reviewer> (<how it was reviewed>)
```

The `commit-msg` hook refuses a code change without it. The hook only fires on code
paths (`src/`, `tests/`, `scripts/`, `sources/`, `joins/`, `pyproject.toml`,
`uv.lock`). Docs-only commits do not carry the trailer.

`Reviewed-by: none` and `Reviewed-by: pending` are refused outright. A `discovery/*`
branch may carry `Review-owed: Gate 2` instead when no review has run yet; the chained
reviewer job later replaces that with a real `Reviewed-by:` trailer.

Example:

```
feat: add NARA Catalog adapter

Searches the API v2 endpoint for archival descriptions that name the person.

Reviewed-by: qwen3.7-plus (delegated subagent review)
```

## The brief to hand the reviewer

```
You are an independent reviewer. You did NOT write this change. Review the diff and
improve it by editing the files. Do NOT commit.

The repo's non-negotiable: every derived claim must trace to the source record it came
from. Losing a provenance link is a correctness bug, not a style question.

Work in this order:
 1. Requirements check — does the change do what the task said? Follow any issue, PR or
    plan reference. Infer from the diff, comments and commit messages otherwise.
 2. Read the advisory trope findings from `uv run python -m scripts.checks` and deal with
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
`uv run python -m scripts.checks --full`; it must pass. Report a short bulleted list of
what you changed and why, what you left alone, and what needs a human decision.
```

## What the reviewer does not do

The reviewer does not:
- Restructure the architecture
- Rename public commands
- Add features
- Invent any number or threshold
- Commit

The reviewer flags those for the human instead.
