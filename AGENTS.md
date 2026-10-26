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

Run `uv run python scripts/checks.py` before you commit. The git hooks run it for you
(`.githooks/pre-commit` is fast; `.githooks/pre-push` adds ruff and pytest) — but a fresh
clone has to enable them once with `git config core.hooksPath .githooks`. Do not use
`--no-verify` to get past a failure you have not understood.

| Rule | Why it exists |
|---|---|
| A new model **must** be registered in `TABLES` in `models.py`, and the table name must be the snake_case of the class name | An unregistered model has no table, and the insert path iterates `TABLES`, so its rows vanish with no error |
| Source endpoints and property maps live in `sources/*.yaml`, never in code | Adding a source must be a data change. A URL in a module is where that stops being true |
| Every source manifest declares `licence.status` (`open` / `restricted` / `needs-check`) | The catalog records why a source is unusable rather than pretending it does not exist |
| Every join recipe declares a `strategy` and `output: candidate` | A recipe that emits a merged identity directly breaks the rule that a machine proposes and a person decides |
| Library modules return values; only `cli.py` prints | A caller (the CLI, a report renderer, a test) owns the format. A stray `print` corrupts piped output |
| SQL is parameterized; never an f-string or `.format()` | Injection, and it hides the query from review |
| Every module has `tests/test_<module>.py`, or is in `NO_TEST_ALLOWED` with a reason | The next change to a module should not have to hunt for its tests |

## Rules no check can enforce, so hold yourself to them

- **A candidate is not a link.** Machine output proposes (`match_candidate`); a person
  decides (`person_link`, via `genealogy decide … accept --source-id …`). Never write a
  link from matching code, and never make accepting one implicit.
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

## Review before you push

Two gates, in order.

1. **Deterministic.** `uv run python scripts/checks.py --full` (ruff + pytest + the
   invariants). The hooks run this automatically. It must be green.
2. **Independent review.** Dispatch a review subagent with the brief below, then run
   `scripts/checks.py --full` again on whatever it changed. The reviewer must not be the
   agent that wrote the code — fresh context finds what the author cannot.

```
You are an independent reviewer. You did NOT write this change. Review the diff and
improve it by editing the files. The repo's non-negotiable: every derived claim must
trace to the source record it came from; losing a provenance link is a correctness bug.

Review for, and fix: correctness and silent failure paths; consistency with the
surrounding code (naming, layering, error reporting); maintainability and
extensibility (duplicated logic, values that belong in a manifest, abstractions that
will not survive a second source adapter); readability (names that lie, comments that
restate the code); and testing (tests that assert nothing, missing branches).

Also find guardrails that are missing: a rule this change relies on that no
deterministic check enforces. Add it to scripts/checks.py and describe it here.

Do not restructure the architecture, rename public commands, add features, or invent
any number or threshold — flag those for the human instead. Run `uv run pytest -q` when
done; it must pass. Report what you changed, what you left alone, and what needs a
human decision.
```

## Layout

- `src/genealogy/` — `models.py` (canonical schema), `schema.py` (DDL), `gedcom.py`,
  `ingest.py`, `wikidata.py` (adapters), `identity.py`, `links.py`, `query.py`, `cli.py`
- `sources/` — one manifest per source: endpoint, licence, property map
- `joins/` — join recipes (identity resolution, and later place matching)
- `scripts/checks.py` — the deterministic guardrails
- `tests/` — one file per module, plus `test_golden_path.py` for end-to-end provenance

## Who decides what

Josh owns the wedge, the canonical schema, identity-resolution thresholds, anything
customer-facing, and every number in a proposal. Agents implement agreed work, propose
options with tradeoffs, and flag rather than assume.
