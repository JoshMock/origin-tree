# Join recipe reference

Join recipes live in `joins/`. Each recipe declares a strategy, an output type, and the parameters the strategy needs. The code reads the recipe and does the work; tuning a threshold is a data change rather than a code change.

## Directory structure

- `joins/identity/`: recipes for person identity resolution
- `joins/place/`: recipes for place matching

## Shipped recipes

### Identity recipes

**`joins/identity/deterministic.yaml`**

Deterministic identity resolution on external identifiers. Two people carrying the same identifier value under the same scheme are the same individual.

```yaml
id: exact-identifier
kind: join
title: Deterministic identity resolution on external identifiers
strategy: exact_identifier
score: 1.0
schemes:
  - wikidata
  - familysearch
  - loc
  - viaf
output: candidate
```

The `schemes` list is the part worth reading twice. It lists only identifier systems that are globally unique. A GEDCOM xref is scoped to its own file, so two sources both containing `@I1@` are strangers, not the same person. Adding a scheme here is a claim that its values are unique across every dataset in the world.

**`joins/identity/scored.yaml`**

Scored identity resolution on names, dates, and places.

```yaml
id: scored
kind: join
title: Scored identity resolution on names, dates, and places
strategy: scored
score: 0.7
thresholds:
  name_similarity: 0.85
  birth_date_years: 2
  birth_place_km: 25
weights:
  name: 0.5
  date: 0.3
  place: 0.2
emit_threshold: 0.7
output: candidate
```

Signals and their gates:

- Name similarity ≥ 0.85 (SequenceMatcher on normalized names)
- Birth date within 2 years
- Birth place within 25 km

Scoring: weights are `name=0.5, date=0.3, place=0.2` (sum=1.0). When a signal is missing, weights are renormalized over the remaining signals. The combined score must clear the emit threshold (0.7) AND each available signal must pass its own gate.

### Place recipes

**`joins/place/exact_identifier.yaml`**

Deterministic place matching on external identifiers.

```yaml
id: place-exact-identifier
kind: join
title: Deterministic place matching on external identifiers
strategy: exact_identifier
score: 1.0
schemes:
  - wikidata
  - openhistoricalmap
output: candidate
```

**`joins/place/scored.yaml`**

Scored place matching on names, validity windows, and coordinates. Every number is the person rule's number by decision.

```yaml
id: place-scored
kind: join
title: Scored place matching on names, validity windows, and coordinates
strategy: scored
score: 0.7
thresholds:
  name_similarity: 0.85
  valid_window_years: 2
  coordinate_km: 25
weights:
  name: 0.5
  date: 0.3
  place: 0.2
emit_threshold: 0.7
output: candidate
```

## Recipe fields

| Field | Type | Description |
|-------|------|-------------|
| `id` | string | Unique identifier for the recipe |
| `kind` | string | Always `join` |
| `title` | string | Human-readable name |
| `strategy` | string | The strategy name: `exact_identifier` or `scored` |
| `score` | number | The score for exact matches (1.0) or the emit threshold |
| `schemes` | list | For `exact_identifier`: which identifier schemes to match on |
| `thresholds` | mapping | For `scored`: gate values for each signal |
| `weights` | mapping | For `scored`: weight for each signal |
| `emit_threshold` | number | For `scored`: minimum combined score to propose |
| `output` | string | Always `candidate` |

## Strategies

### exact_identifier

Two entities carrying the same identifier value under the same scheme are the same entity. No scoring, no guessing. The `schemes` list declares which identifier systems are globally unique and safe to match on.

Output: candidates at score 1.0.

### scored

Fuzzy matching on multiple signals. Each signal has a gate it must pass, and the combined weighted score must clear the emit threshold. When a signal is missing, it is skipped and noted in the evidence rather than counted against the pair.

Output: candidates at the emit threshold or above.

## Output

Every recipe outputs candidates, not links. The machine proposes (`match_candidate` or `place_candidate` rows); a person decides (`person_link` or `place_link` rows via `genealogy decide` or `genealogy decide-place`).

## Running a recipe

```bash
uv run genealogy resolve --recipe joins/identity/scored.yaml --database <path>
uv run genealogy resolve-place --recipe joins/place/scored.yaml --database <path>
```

Or propose from every shipped recipe:

```bash
uv run genealogy place-candidates --propose --database <path>
```

## Adding a new recipe

Create a YAML file in `joins/identity/` or `joins/place/` following the structure above. The quality gate checks validate that:

- Every recipe declares a `strategy`
- Every recipe declares `output: candidate`
- The strategy is one the code knows about
