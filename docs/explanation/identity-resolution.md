# Identity resolution

Identity resolution in this repo is recipe-driven, candidate-only, and deterministic
where it can be. A machine proposes; a person decides. The two steps are different
tables, different commands, and different checks.

## The rule: a candidate is never a link

`MatchCandidate` (`src/genealogy/models.py:219`) and `PersonLink`
(`src/genealogy/models.py:144`) are separate tables on purpose. A candidate is
machine output; a link is a human decision. The schema enforces the split:

- `match_candidate` rows carry `decision` (`pending`, `accepted`, `rejected`) and
  `evidence` (NOT NULL — a proposal that cannot say why it exists is not storable).
- `person_link` rows carry `source_id` naming who asserted the equivalence.
- `genealogy decide <candidate_id> accept --source-id <who>` is the only thing that
  writes a `person_link`. Matching code never writes one.

The same split exists for places: `PlaceCandidate` (`src/genealogy/models.py:300`)
and `PlaceLink` (`src/genealogy/models.py:276`), with `decide` in
`src/genealogy/places.py:490-529` as the only writer of `place_link`.

The two candidate tables are not one generalised table on purpose: they carry
different columns (person ids versus place ids), and generalising means rewriting the
shipped person path. Generalise when a third entity kind needs candidates, not
before (`src/genealogy/models.py:303-308`).

## Person resolution: two strategies

`src/genealogy/identity.py` dispatches on `strategy` in the recipe YAML
(`identity.py:111-128`). Two strategies ship:

### exact_identifier (deterministic)

`joins/identity/deterministic.yaml` declares `strategy: exact_identifier`, a score
of 1.0, and a list of schemes whose values are globally unique: `wikidata`,
`familysearch`, `loc`, `viaf`. The code groups `person_identifier` rows by scheme
and value, and every pair sharing a value becomes a candidate at score 1.0 with the
identifier itself as evidence (`identity.py:131-177`).

A scheme whose values are only unique inside one file (a GEDCOM xref) never belongs
here: two sources both holding `@I1@` are strangers, not the same person. Adding a
scheme to the recipe is a claim that its values are unique across every dataset in
the world.

### scored (fuzzy)

`joins/identity/scored.yaml` declares `strategy: scored` with thresholds, weights,
and an emit threshold. The code scores every pair of people on three signals:

- **Name similarity** (SequenceMatcher on normalised names, gate ≥ 0.85). Names are
  the strongest signal because they are almost always present and typos are common.
- **Birth date gap** (years between extracted years, gate ≤ 2). GEDCOM dates are
  fuzzy (`ABT 1900`, `BET 1899 AND 1901`); a 2-year window absorbs recording error.
- **Birth place distance** (Haversine km, gate ≤ 25 km). Skipped when either place
  lacks coordinates; noted in the evidence.

Every present signal must pass its own gate. Weights are renormalised over whichever
signals are present. The combined score must clear the emit threshold (0.7). A pair
with name=0.9, date=1 year, but place=30 km is rejected because the place gate fails
(`identity.py:270-322`).

Thresholds are fixed by the product owner, not defaults. Each one trades recall
against precision: tighter gates miss real matches but merge fewer strangers. The
recipe file records them; the code reads them. Tuning a threshold is a data change,
not a code change.

## Place resolution mirrors person resolution

`src/genealogy/places.py` is the mirror of `identity.py` for places. Two strategies
ship under `joins/place/`:

- `exact_identifier.yaml` — two rows carrying the same identifier under a declared
  scheme (`wikidata`, `openhistoricalmap`), score 1.0. OHM element ids carry their
  type (`node/2124708242`, `way/198765432`) because node 42 and way 42 are different
  places.
- `scored.yaml` — fuzzy names, overlapping validity windows, nearby coordinates.
  Every number is the person rule's number by decision D7: name ≥ 0.85, window gap ≤
  2 years, coordinates ≤ 25 km, weights 0.5/0.3/0.2, emit at 0.7. The recipe records
  the measured limitation of that reuse: a record's free-text place and a gazetteer
  name differ by an administrative hierarchy (`Wilkesboro` vs `Wilkesboro, Wilkes
  County, North Carolina` = 0.408), which the person gate cannot see.

`places.py:222-232` runs every shipped recipe in order (deterministic first, so a
pair whose sources already agree on an identifier becomes a 1.0 candidate rather
than a fuzzy one). This is what `genealogy place-candidates --propose` runs.

## Why the split matters

A candidate is a proposal. A link is a decision. The split enforces the rule that
identity resolution is reviewable: a human looks at the evidence, accepts or rejects,
and the decision is recorded. A machine that merges automatically would write links
without evidence, and a wrong merge is invisible until someone notices two people
have the same assertions.

The candidate tables carry `evidence` (NOT NULL) so a proposal that cannot say why
it exists is not storable. The link tables carry `source_id` so every link names who
asserted it. The two tables together make the rule mechanical: matching code writes
candidates, only `decide` writes links, and the guardrails check that every recipe
declares `output: candidate` (`scripts/checks.py:142-162`).
