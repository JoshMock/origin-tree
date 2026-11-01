# How to propose and decide a place match

Run place resolution to propose candidate equivalences between places, then accept or reject each candidate.

## Prerequisites

- A database with at least two places
- Optionally, external identifiers attached to places (for the deterministic recipe)

## Propose candidates

Run a place join recipe to propose candidate matches:

```bash
uv run genealogy resolve-place --database <path>
```

This runs the default recipe (or the one specified with `--recipe`). To run a specific recipe:

```bash
uv run genealogy resolve-place --recipe joins/place/scored.yaml --database <path>
```

Or propose from every shipped place recipe:

```bash
uv run genealogy place-candidates --propose --database <path>
```

Output:

```
proposed 1 new candidate(s)
1f45e73774a50d7f  [pending]  score 0.923077  scored
  0bc6955f1b229f69  Wilkesboro, Wilkes, North Carolina, USA
  cdaa2ec7e1eba46f  North Wilkesboro, Wilkes, North Carolina, USA
  scored match: name_sim=0.923; skipped signals: date, place
```

## List candidates

See all proposed place candidates and their decision state:

```bash
uv run genealogy place-candidates --database <path>
```

To filter by decision state:

```bash
uv run genealogy place-candidates --decision pending --database <path>
uv run genealogy place-candidates --decision accepted --database <path>
uv run genealogy place-candidates --decision rejected --database <path>
```

## Accept a candidate

Accepting a candidate writes a `place_link` row, which is the only thing that merges two place IDs:

```bash
uv run genealogy decide-place <candidate_id> accept --source-id <who> --database <path>
```

Example:

```bash
uv run genealogy decide-place 1f45e73774a50d7f accept --source-id curator:you --database tutorial.duckdb
```

The `--source-id` is required because a link names who asserted it.

## Reject a candidate

Rejecting a candidate records the decision so re-running the recipe does not propose it again:

```bash
uv run genealogy decide-place <candidate_id> reject --database <path>
```

## What happens

A place candidate is a proposal, not a merge. The machine proposes (`place_candidate` rows); a person decides (`place_link` rows). Accepting writes the link; rejecting records the decision. Neither deletes the candidate row.

## Recipes

Two place recipes ship with the repository:

- `joins/place/exact_identifier.yaml`: two places carrying the same identifier value under the same scheme are the same place. Score 1.0. Only globally unique schemes are listed (Wikidata, OpenHistoricalMap).
- `joins/place/scored.yaml`: fuzzy names, overlapping validity windows, nearby coordinates. Every number is the person rule's number by decision.

Both recipes output candidates, not links.

## Next steps

- [Query a person and read its provenance](user-query-a-person.md)
