# Add a join recipe

A join recipe proposes candidate equivalences between two rows that might be the
same entity. A recipe is a YAML file under `joins/` (grouped by entity kind:
`joins/identity/` for people, `joins/place/` for places). The code reads the recipe
and dispatches on `strategy`. A recipe that could emit a merged identity directly
would break the rule that a machine proposes and a person decides.

## Before you start

Decide which entity kind the recipe joins. v0 ships two: people
(`joins/identity/`) and places (`joins/place/`). If you need a third, the candidate
tables are not generalised on purpose: they carry different columns, and
generalising means rewriting the shipped person path. Generalise when a third entity
kind needs candidates, not before.

## 1. Write the recipe YAML

Create a YAML file under the appropriate directory. The recipe must declare:

```yaml
id: my-recipe
kind: join
title: What this recipe does
strategy: exact_identifier  # or scored, or a new strategy the code supports
output: candidate
```

`output: candidate` is required. `check_recipes_propose_candidates`
(`scripts/checks.py:142-162`) refuses any recipe that does not declare it. A recipe
that emits a merged identity directly breaks the rule that a machine proposes and a
person decides.

### exact_identifier strategy

For deterministic matching on shared external identifiers. Declare the schemes whose
values are globally unique:

```yaml
strategy: exact_identifier
score: 1.0
schemes:
  - wikidata
  - familysearch
```

A scheme whose values are only unique inside one file (a GEDCOM xref) never belongs
here: two sources both holding `@I1@` are strangers, not the same person. The code
groups identifier rows by scheme and value, and every pair sharing a value becomes a
candidate at the declared score with the identifier itself as evidence.

### scored strategy

For fuzzy matching on names, dates, and places. Declare thresholds, weights, and an
emit threshold:

```yaml
strategy: scored
thresholds:
  name_similarity: 0.85
  birth_date_years: 2
  birth_place_km: 25
weights:
  name: 0.5
  date: 0.3
  place: 0.2
emit_threshold: 0.7
```

Every present signal must pass its own gate. Weights are renormalised over whichever
signals are present. The combined score must clear the emit threshold. Thresholds are
fixed by the product owner, not defaults. Each one trades recall against precision:
tighter gates miss real matches but merge fewer strangers.

## 2. Add the strategy to the code (if new)

If you are using `exact_identifier` or `scored`, the code already supports it. If
you are adding a new strategy, add a branch to the dispatcher in
`src/genealogy/identity.py:111-128` (for people) or `src/genealogy/places.py:206-219`
(for places). The dispatcher reads `recipe["strategy"]` and calls the corresponding
function. The function must return a list of candidate dicts with `candidate_id`,
`left_person_id` (or `left_place_id`), `right_person_id` (or `right_place_id`),
`score`, `evidence`, and `recipe_id`.

The function must not write a link. It writes a candidate row with `decision:
pending`. Only `decide()` writes a link.

## 3. Write the tests

Create or extend `tests/test_identity.py` (for people) or `tests/test_places.py`
(for places). Test the recipe end to end: load a fixture database, run the recipe,
assert the expected candidates are proposed with the expected scores and evidence.

Test that re-running the recipe is a no-op. A pair that is already linked or already
has a candidate (accepted or rejected) is left alone, so a rejection is never
silently re-proposed on the next run.

Test that the recipe does not write a link. Assert that `person_link` (or
`place_link`) is empty after running the recipe.

## 4. Run the guardrails

```bash
uv run python scripts/checks.py
```

The fast checks run in seconds. `check_recipes_propose_candidates` asserts every
recipe declares `strategy` and `output: candidate`. If it passes, commit. The
pre-push hook runs the full suite.

## 5. Run the review protocol

Hand the diff to an agent that did not write it. The reviewer applies fixes as it
goes and does not commit. Attest the review in the commit message:

```
Reviewed-by: <reviewer> (<how it was reviewed>)
```

## 6. Run the recipe

```bash
uv run genealogy resolve --recipe joins/identity/my-recipe.yaml
uv run genealogy candidates
```

Review the candidates. Accept or reject with:

```bash
uv run genealogy decide <candidate_id> accept --source-id curator:you
uv run genealogy decide <candidate_id> reject
```

Accepting writes a `person_link` row naming who asserted it. Rejecting keeps the row
and records the decision, so the proposal is not resurrected by the next run.
