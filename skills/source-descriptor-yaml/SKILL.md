---
name: source-descriptor-yaml
description: "Use when writing a source descriptor YAML for the genealogy data layer. Produces a valid manifest that passes the repo's checks and documents the source honestly."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos]
metadata:
  hermes:
    tags: [genealogy, catalog, yaml, source, validation]
    category: data-engineering
---

# Writing a source descriptor YAML

A source descriptor is the only way a new dataset enters the system. It says where the data lives,
what it means, how to acquire it, and what licence it carries. It never vendors the data itself.

Two rules from `sources/README.md`:

1. A descriptor never vendors the data. It points at the data and records the licence.
2. Nothing reaches the canonical tables except through a descriptor.

The validator in `scripts/checks.py` enforces one field above all others: **`licence.status` must be
present and must be one of `open`, `restricted`, or `needs-check`**. An unstated status is the one
answer that is always wrong.

## The skeleton

Start from this, fill every section, and delete nothing without a reason:

```yaml
# <Source name> — one-line description of what the dataset is.
#
# This manifest is the source descriptor. It declares where the data lives and
# how a claim maps into the canonical tables. The adapter in src/genealogy/<adapter>.py
# reads this file and does the work; nothing here hardcodes a URL in code.
id: <snake_case_id>
title: <Human-readable title>
kind: source
provider: <Institution or maintainer>

acquisition:
  method: api | file | scrape | bulk_download | manual
  urls:
    - <the working endpoint, verbatim>
  params: <query parameters that matter>
  auth: none | api_key | oauth | account
  size_estimate: <KB/MB/GB per request or per dump>
  refresh: continuous | daily | monthly | annual | one-off

coverage:
  dates: <range or "all">
  places: <region>
  entities: [person, place, event, organization, newspaper_page]

licence:
  status: open | restricted | needs-check
  id: <SPDX id when known>
  url: <the licence or rights statement URL>
  note: >-
    <What the licence actually allows, and what it does not. Put the caveat here
    rather than asserting a blanket clearance.>

schema:
  entity:
    - {name: <field>, type: <string|date|integer|boolean>}
  # Optional: the predicate this source emits and the confidence/method to record.
  mention_predicate: <predicate>
  confidence: <asserted|inferred|conflicting>
  method: <adapter_method_name>
  # Optional: a URL template for the record pointer. The adapter substitutes
  # placeholders (e.g. {viaf_id}) to produce clickable citation targets.
  # Without this, the adapter falls back to a plain-text pointer.
  record_url_template: "<url template with {placeholder}>"

joins:
  - target: <canonical table or other source>
    via: >-
      <How records connect. Never claim an automatic identity here — a candidate is
      not a link. Name the signals and leave matching thresholds to a human.>

provenance:
  required: true
  record_pointer: <the field or URL that becomes the assertion's source_record_id>
```

## Field guidance

### `id`, `title`, `kind`, `provider`
- `id` is a stable snake_case handle used by adapters and tests. Changing it later breaks stored
  `source_id` values, so choose it once.
- `kind` is always `source` for an external dataset. Leave room for `derived` later.
- `provider` names the institution, not the website.

### `acquisition`
- `method: api` for a JSON/XML API; `file` for a bulk download or local GEDCOM; `bulk_download`
  for large multi-file downloads (page images, transcription sets); `manual` for lookups that
  require a human at the keyboard (subscription sites with no bulk path); `scrape` only as a
  last resort and say why in the comments.
- `urls` must contain the endpoint you actually tested. Put the date you tested it in a comment.
  **A URL in code is a failed review.** The repo's check greps for `https?://` in source files.
- `params` should include only what the adapter sends. If the API needs `fo=json`, say so.
- For Socrata/SODA APIs, the manifest also carries `dataset_id`, `columns` (the exact field
  names the API returns), and `query_templates` (the SoQL patterns the adapter substitutes
  into). Nothing about the API's shape lives in code; the adapter reads it all from the
  manifest. The NYC Hart Island burial records descriptor is the worked example.
- Every URL in `urls` must answer a bare request on its own, because the fetchability probe
  (`genealogy probe`) requests exactly that. A parameterised endpoint (one that returns 400 or 404
  without a query) belongs in the adapter's call and in a comment, never in `urls` — otherwise the
  probe demotes a source that works, which is as misleading as a dead URL wearing a fresh badge.
- **The URL must be where the data is, not a page about it.** A research guide, a project's history
  page, a park or society homepage, or a "how to search" write-up answers HTTP 200 and holds no
  records. Declaring one turns a dead or missing data endpoint into a green badge, which is worse
  than declaring the real endpoint and letting it demote. If the real endpoint does not answer, say
  so in the comment and let the entry show `failed`; an honest failure is the point of the probe.
- **A manual source with no online interface declares `urls: []`.** Some records - Vermont's town
  clerk deeds and cemetery registers are the example - are only ever read in person or ordered as a
  certified copy. There is no search page and no download, so there is nothing to probe, and the
  empty list makes the probe record `unknown`: "nothing to check", which is not the same claim as
  `ok`. Do not put the overseeing agency's or society's homepage in `urls` to fill the gap. An
  agency that regulates the clerks who hold the records is not where the records are. Name the
  entry point in a comment and the terms page in `licence.url` instead.
- `auth: none` is the common case. If a key is needed, say where it comes from and never commit it.
- `size_estimate` and `refresh` are honest guesses that help someone decide whether to run it. Say
  "unknown" rather than inventing precision.
- **SRW and similar search APIs** may need extra fields in the manifest: `query_index` names the
  search index (e.g. `local.personalNames`), `query_relation` names the relation (e.g. `all`), and
  `delay_seconds` sets the polite pause between sequential requests. The adapter builds the query
  from these; the code never names an index or relation.

**`bulk_download` shape.** When `method: bulk_download`, the manifest declares the files the adapter
reads from the cache, the cache directory, and any filtering rules. The adapter never hardcodes a
URL or file path; it reads everything from the manifest. The cache is fetched by an explicit
`make fetch-<source>` target (never implicitly), gitignored, and the adapter refuses with a clear
message when the cache is absent. Example (GeoNames):

```yaml
acquisition:
  method: bulk_download
  urls:
    - https://download.geonames.org/export/dump/
  bulk_dump:
    country_file: US.zip
    admin1_file: admin1CodesASCII.txt
    admin2_file: admin2CodesASCII.txt
    feature_classes: [P, A]
  cache_dir: .cache/geonames
  auth: none
  size_estimate: 71 MB (US.zip)
  refresh: daily
```

The `bulk_dump` block names the files the adapter reads (relative to `cache_dir`), any filtering
rules (e.g., `feature_classes` to import only populated places and admin divisions), and the cache
location. The Makefile target downloads the files with a user-agent header and the adapter reads
from the cache.

### `coverage`
- `dates` is the range the dataset covers, not the range you plan to query.
- `entities` lists the canonical table families this source can produce. `newspaper_page` and
  `person` are different enough to be worth naming separately.

### `licence`
- **`status` is mandatory.** `open` means redistribution and reuse are permitted; `restricted`
  means the data cannot be redistributed; `needs-check` means the terms are unclear and a human must
  look. Do not mark something `open` because the website is public — public access is not a licence.
- `url` points at the rights statement. If there is no stable URL, say so in `note`.
- `note` should carry the caveat that matters. For newspapers: pre-1929 pages are public domain;
  later items leave the assessment to the user. For Wikidata: entity data is CC0 but cited sources
  keep their own rights. Write that down instead of claiming blanket clearance.
- If the licence is unclear, `needs-check` plus a note naming the open question is a valid answer.
  Guessing `open` is not.

### `schema`
- `entity` lists the fields the adapter extracts. Use `type: date` only when the value is a date;
  fuzzy GEDCOM dates (`ABT 1820`) stay strings so precision is not lost.
- If the source emits an assertion rather than a row, name the `predicate`, `confidence`, and
  `method` here so the adapter does not hardcode them.
- `record_kind` names the kind of record the adapter writes. A burial record from a municipal
  potter's field is not the same thing as a newspaper mention, and the record kind says so. The
  citation and the report both use this to label the evidence honestly.
- Field names must match what the payload actually contains. A field called `description` may not
  contain the description; read one real payload before keying logic on a name.

### `joins`
- State the signals, not the verdict. "Name + date + place" is a join description. "Same person" is
  a conclusion the system must not store without a human decision.
- If the source cannot join yet, write that down rather than leaving the key absent. An empty
  `joins:` is more honest than a fabricated one.

### `provenance`
- `required: true` for every source. The repo's non-negotiable is that every derived claim traces to
  the record it came from.
- `record_pointer` names the field or URL that becomes `source_record_id`. If the source has no
  stable pointer, say so here and explain what the adapter uses instead.

### `search` — for sources the generic engine can query

A site that takes a name and hands back records needs no Python: declare a `search:` block and
`genealogy search <person_id> --source <id>` runs against it. Internet Archive and the NARA Catalog
are the first two mappings; the engine is `src/genealogy/search.py`.

- `url` is the endpoint. `params` maps parameter names to values, with `{name}`, `{year_start}`,
  `{year_end}` and `{row_cap}` as the only placeholders. Do not pre-encode a space as `%20` or `+`;
  the whole parameter set is URL-encoded once, and list values become repeated keys.
- **A placeholder the engine cannot fill is an error, not a warning.** The Internet Archive answers
  `rows={row_cap}` with a well-formed envelope reporting 701 matches and zero documents, so an
  unsubstituted placeholder produces a clean run that reads as "no mentions found". The engine
  refuses to send the request instead.
- `auth.type: api_key` names the `env_var` holding the key and the `param` or `header` carrying it.
  With the variable unset the command refuses and writes nothing. Never let a request go
  unauthenticated "to see what happens": NARA answers 200 with an HTML application shell, which is
  indistinguishable from a clean empty result.
- `results_path` is the dotted path to the result array, `total_path` the dotted path to the match
  count. **Declare `total_path`.** With it, a response that reports matches while returning none
  fails loudly; that is a wrong `results_path`, the likeliest mistake in a new mapping and the one
  that otherwise passes for an empty collection.
- `fields` gives dotted paths for the source's own key (`record_key`), `title`, `url` and `date`.
  The key is hashed with the source id to make our `record_id` and is also kept in `record_key`.
  A field the API returns as a one-element array is collapsed, so `['1899']` does not become a date
  nobody can read.
- `url_template` builds the record URL when the API returns only an identifier; declare `url`
  instead (and omit the template) when it returns a ready-made URL.
- `record_kind` is the value written to `record.record_kind`: `book`, `archival_description`,
  `newspaper_page`, or a new name if the artifact is genuinely another kind. Do not reuse an
  existing value for a different artifact.
- `post_filter.fields` lists the fields searched for the name; a hit not containing the name in one
  of them is dropped and logged. Search APIs match loosely - OCR, descriptions, donor records - and
  a loose match is not evidence that this person is mentioned.
- **Verify the mapping live before committing it.** A mapping checked only against a stored fixture
  encodes the shape you guessed, and the fixture was written by the same guess.

## Validation checklist

Before considering a descriptor done:

1. `licence.status` is present and is `open`, `restricted`, or `needs-check`.
2. No URL appears in any `src/` file for this source. The endpoint lives here.
3. The `urls` entry was tested live and the response shape was inspected. Note the test date in a
   comment.
4. `schema.entity` fields match the real payload. One field name that lies will silently produce
   empty columns.
5. `joins.via` describes signals, not identities. No automatic `person_link`.
6. `provenance.record_pointer` names a real field or URL. If it is absent, the descriptor says so.
7. Run `uv run python scripts/checks.py` — the manifest licence check must pass.
8. For a `search:` block: a live request with the declared parameters resolved both `results_path`
   and `total_path`, and at least one returned hit survived `post_filter`. If no hit survived, say so
   in a comment — a mapping that has never produced a row is untested, not working.

## Common failure modes

These produce a descriptor that looks valid and behaves wrongly:

- **A dead endpoint copied from a tutorial.** Test the URL before writing it. A search engine will
  offer the dead URL first because older tutorials rank better. Put the working endpoint in, and the
  dead one in a comment so the next person does not repeat the mistake.
- **A field's name is not its content.** `description` held an arbitrary OCR chunk, not the matching
  text. If a filter is built on the wrong field, it drops every hit and passes its own test.
- **Pagination names are inverted.** In the LOC API, `of` is the result count and `total` is the page
  count. A downstream count silently becomes a page count. Read one payload and record the shape.
- **Assuming a public website means an open licence.** Public access is not permission to
  redistribute. Mark `needs-check` and name the question.
- **Claiming an automatic join.** A name match is not an identity. Write the signals and let a human
  accept the candidate.
- **A `search:` block that has never returned a row.** A wrong `results_path`, an unsubstituted
  `{placeholder}` or a filter on a field that holds no text all produce the same clean output: "no
  mentions found". Point the block at a name that certainly exists in the collection once, live, and
  watch a row land.
- **Vendoring the data.** A descriptor points at the data. If the licence does not allow
  redistribution, the data stays where it lives and the descriptor records that.

## Validation

`scripts/checks.py` recurses into `sources/` with `rglob("*.yaml")`, so nested paths
(`sources/<country>/<kind>/<source>.yaml`) are covered by the licence check. A descriptor
placed in any subdirectory is still validated.
