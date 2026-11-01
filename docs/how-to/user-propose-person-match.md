# How to propose and decide a person match

Run identity resolution to propose candidate equivalences between people, then accept or reject each candidate.

## Prerequisites

- A database with at least two people
- Optionally, external identifiers attached to people (for the deterministic recipe)

## Propose candidates

Run a join recipe to propose candidate matches:

```bash
uv run genealogy resolve --database <path>
```

This runs the default recipe (or the one specified with `--recipe`). Output:

```
b8d007410517673b  score 1.00  both carry wikidata Q999
    4b10ec0f3d7825af ~ 6b2d288711e6ac23

1 candidate(s). Review with `genealogy candidates`.
```

To run a specific recipe:

```bash
uv run genealogy resolve --recipe joins/identity/scored.yaml --database <path>
```

## List candidates

See all proposed candidates and their decision state:

```bash
uv run genealogy candidates --database <path>
```

Output:

```
b8d007410517673b  score 1.00  [pending]  (exact_identifier)
    William Pitt /Waugh/ Jr  4b10ec0f3d7825af
    William Pitt /Waugh/  6b2d288711e6ac23
    why: both carry wikidata Q999

1 candidate(s). Decide with `genealogy decide <id> accept|reject`.
```

To filter by decision state:

```bash
uv run genealogy candidates --decision pending --database <path>
uv run genealogy candidates --decision accepted --database <path>
uv run genealogy candidates --decision rejected --database <path>
uv run genealogy candidates --decision all --database <path>
```

## Accept a candidate

Accepting a candidate writes a `person_link` row, which is the only thing that merges two person IDs:

```bash
uv run genealogy decide <candidate_id> accept --source-id <who> --database <path>
```

Example:

```bash
uv run genealogy decide b8d007410517673b accept --source-id curator:you --database tutorial.duckdb
```

Output:

```
accepted b8d007410517673b: linked, and the report will now show both sides
```

The `--source-id` is required because a link names who asserted it.

## Reject a candidate

Rejecting a candidate records the decision so re-running the recipe does not propose it again:

```bash
uv run genealogy decide <candidate_id> reject --database <path>
```

Example:

```bash
uv run genealogy decide b8d007410517673b reject --database tutorial.duckdb
```

Output:

```
rejected b8d007410517673b: it will not be proposed again
```

## What happens

A candidate is a proposal, not a merge. The machine proposes (`match_candidate` rows); a person decides (`person_link` rows). Accepting writes the link; rejecting records the decision. Neither deletes the candidate row: the decision field changes from `pending` to `accepted` or `rejected`.

## Recipes

Two identity recipes ship with the repository:

- `joins/identity/deterministic.yaml`: two people carrying the same identifier value under the same scheme are the same individual. Score 1.0. Only globally unique schemes are listed (Wikidata, FamilySearch, LOC, VIAF).
- `joins/identity/scored.yaml`: fuzzy matching on names, dates, and places. Score thresholds and weights are product decisions, not defaults.

Both recipes output candidates, not links.

## Next steps

- [Query a person and read its provenance](user-query-a-person.md)
- [Run a report](user-run-report.md)
