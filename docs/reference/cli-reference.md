# CLI command reference

Every subcommand of `genealogy` and its flags. Generated from `--help` output.

## Global options

```
genealogy [-h] [--version] <subcommand> ...
```

- `-h, --help`: show help message
- `--version`: show program version

## Subcommands

### init

Create the local database and load the canonical schema.

```
genealogy init [--database DATABASE]
```

| Flag | Description |
|------|-------------|
| `--database DATABASE` | path to the DuckDB database |

### schema

Print the canonical schema as SQL DDL.

```
genealogy schema
```

### migrate

Upgrade an existing database to the canonical schema, in place.

```
genealogy migrate [--database DATABASE] [--set TABLE.COLUMN=VALUE]
```

| Flag | Description |
|------|-------------|
| `--database DATABASE` | path to the DuckDB database |
| `--set TABLE.COLUMN=VALUE` | value for a NOT NULL column the old table lacks; repeatable, never guessed |

### probe

Probe every source manifest URL and write the freshness index.

```
genealogy probe [--out OUT] [--dry-run]
```

| Flag | Description |
|------|-------------|
| `--out OUT` | where to write the generated index (default: `catalog/index.json`) |
| `--dry-run` | list what would be probed without making network calls |

### backlog

Rank catalogued sources that have no adapter and no search block.

```
genealogy backlog [--root ROOT] [--probe PROBE] [--method METHOD] [--limit LIMIT]
```

| Flag | Description |
|------|-------------|
| `--root ROOT` | manifest root to read (default: `sources`) |
| `--probe PROBE` | probe index the nightly run wrote (default: `catalog/index.json`) |
| `--method METHOD` | only entries whose manifest declares this acquisition method, e.g. `api` |
| `--limit LIMIT` | show only the top N entries of the ranked list |

### browse

Serve the source catalog as a local web UI.

```
genealogy browse [--sources SOURCES] [--host HOST] [--port PORT] [--probe PROBE] [--offline]
```

| Flag | Description |
|------|-------------|
| `--sources SOURCES` | manifest root to read (default: `sources`) |
| `--host HOST` | address to bind (default: `127.0.0.1`) |
| `--port PORT` | port to listen on (default: `8765`) |
| `--probe PROBE` | probe index to read for freshness (default: `catalog/index.json`) |
| `--offline` | serve the pages but refuse to fetch live previews |

### ingest

Load a GEDCOM into the canonical tables.

```
genealogy ingest --gedcom GEDCOM --source-id SOURCE_ID [--database DATABASE]
```

| Flag | Description |
|------|-------------|
| `--gedcom GEDCOM` | path to the GEDCOM file (required) |
| `--source-id SOURCE_ID` | catalog id for the file, e.g. `waugh-ged` (required) |
| `--database DATABASE` | path to the DuckDB database |

### person

Print every assertion about one person.

```
genealogy person [--database DATABASE] person_id
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_id` | the person to query (positional, required) |
| `--database DATABASE` | path to the DuckDB database |

### report

Render one person's evidence-linked timeline as Markdown or HTML.

```
genealogy report [--format {markdown,html}] [--out OUT] [--database DATABASE] person_id
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_id` | the person to report on (positional, required) |
| `--format {markdown,html}` | output format; `markdown` is the default |
| `--out OUT` | write to this file instead of stdout |
| `--database DATABASE` | path to the DuckDB database |

### persons

List every person in the database.

```
genealogy persons [--database DATABASE]
```

| Flag | Description |
|------|-------------|
| `--database DATABASE` | path to the DuckDB database |

### link

Record that two person ids are the same individual.

```
genealogy link --source-id SOURCE_ID [--method METHOD] [--confidence {asserted,inferred,conflicting}] [--source-record-id SOURCE_RECORD_ID] [--database DATABASE] person_a person_b
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_a` | first person ID (positional, required) |
| `person_b` | second person ID (positional, required) |
| `--source-id SOURCE_ID` | who asserts the link, e.g. `curator:josh` (required) |
| `--method METHOD` | how the equivalence was established |
| `--confidence {asserted,inferred,conflicting}` | confidence level |
| `--source-record-id SOURCE_RECORD_ID` | optional pointer into the asserting source |
| `--database DATABASE` | path to the DuckDB database |

### wikidata

Fetch Wikidata entities and load their claims.

```
genealogy wikidata [--manifest MANIFEST] [--timeout TIMEOUT] [--database DATABASE] qids [qids ...]
```

| Argument/Flag | Description |
|---------------|-------------|
| `qids` | one or more Wikidata QIDs, e.g. `Q42 Q350` (positional, required) |
| `--manifest MANIFEST` | path to the manifest |
| `--timeout TIMEOUT` | request timeout |
| `--database DATABASE` | path to the DuckDB database |

### chronicling

Search Chronicling America for mentions of one person.

```
genealogy chronicling [--manifest MANIFEST] [--timeout TIMEOUT] [--database DATABASE] person_id
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_id` | the person to search for (positional, required) |
| `--manifest MANIFEST` | path to the manifest |
| `--timeout TIMEOUT` | override the manifest timeout |
| `--database DATABASE` | path to the DuckDB database |

### search

Search a catalogued source for mentions of one person.

```
genealogy search --source SOURCE [--timeout TIMEOUT] [--database DATABASE] person_id
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_id` | the person to search for (positional, required) |
| `--source SOURCE` | source manifest id, e.g. `internet_archive` (required) |
| `--timeout TIMEOUT` | override the manifest timeout |
| `--database DATABASE` | path to the DuckDB database |

### identify

Attach an external identifier to a person.

```
genealogy identify --scheme SCHEME --value VALUE --source-id SOURCE_ID [--database DATABASE] person_id
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_id` | the person to identify (positional, required) |
| `--scheme SCHEME` | `wikidata`, `familysearch`, `loc`, `viaf` (required) |
| `--value VALUE` | the identifier itself, e.g. `Q42` (required) |
| `--source-id SOURCE_ID` | who asserts this identifier (required) |
| `--database DATABASE` | path to the DuckDB database |

### resolve

Run a join recipe and propose candidates.

```
genealogy resolve [--recipe RECIPE] [--database DATABASE]
```

| Flag | Description |
|------|-------------|
| `--recipe RECIPE` | path to the recipe YAML |
| `--database DATABASE` | path to the DuckDB database |

### candidates

List proposed equivalences and their review state.

```
genealogy candidates [--decision {pending,accepted,rejected,all}] [--database DATABASE]
```

| Flag | Description |
|------|-------------|
| `--decision {pending,accepted,rejected,all}` | filter by decision state |
| `--database DATABASE` | path to the DuckDB database |

### decide

Accept or reject a candidate.

```
genealogy decide [--source-id SOURCE_ID] [--database DATABASE] candidate_id {accept,reject}
```

| Argument/Flag | Description |
|---------------|-------------|
| `candidate_id` | the candidate to decide (positional, required) |
| `{accept,reject}` | the decision (positional, required) |
| `--source-id SOURCE_ID` | required to accept: a link names who asserted it |
| `--database DATABASE` | path to the DuckDB database |

### leads

List unreviewed name leads (name matches that are not evidence).

```
genealogy leads [--person PERSON] [--source SOURCE] [--database DATABASE]
```

| Flag | Description |
|------|-------------|
| `--person PERSON` | only this person id |
| `--source SOURCE` | only this source manifest id |
| `--database DATABASE` | path to the DuckDB database |

### accept-lead

Promote a name lead to a mention once a human has read it.

```
genealogy accept-lead --person PERSON --record RECORD --source SOURCE [--database DATABASE]
```

| Flag | Description |
|------|-------------|
| `--person PERSON` | the person the lead is about (required) |
| `--record RECORD` | the record id the name was found in (required) |
| `--source SOURCE` | the source manifest id (required) |
| `--database DATABASE` | path to the DuckDB database |

### reject-lead

Record that a name lead is the wrong person.

```
genealogy reject-lead --person PERSON --record RECORD --source SOURCE [--database DATABASE]
```

| Flag | Description |
|------|-------------|
| `--person PERSON` | the person the lead is about (required) |
| `--record RECORD` | the record id (required) |
| `--source SOURCE` | the source manifest id (required) |
| `--database DATABASE` | path to the DuckDB database |

### export

Write the derived dataset as a Frictionless Data Package.

```
genealogy export [--database DATABASE] directory
```

| Argument/Flag | Description |
|---------------|-------------|
| `directory` | where to write the package (positional, required) |
| `--database DATABASE` | path to the DuckDB database |

`datapackage.json` carries a `version` of the form `sha256:<hex>`, a digest over the
exported CSV payload, so the same database always produces the same version and a
different dataset produces a different one. Each resource also declares its `hash`
(MD5, the Frictionless field), `sha256`, and `bytes`, so a consumer can verify a
downloaded file without trusting the transport.

### import-package

Load a Frictionless Data Package into a fresh DuckDB.

```
genealogy import-package [--database DATABASE] directory
```

| Argument/Flag | Description |
|---------------|-------------|
| `directory` | the package directory to read (positional, required) |
| `--database DATABASE` | path to the DuckDB database |

### registry

Write an index of exported packages, so a hub directory can be read as a list of
published datasets rather than as a pile of folders.

```
genealogy registry [--out OUT] directory
```

| Argument/Flag | Description |
|---------------|-------------|
| `directory` | directory holding exported packages (positional, required) |
| `--out OUT` | where to write the index (default: `DIRECTORY/index.json`) |

Each entry names a package at an exact version: `name`, `title`, `version`,
`path` (the package's directory, relative to `directory`), and `resources` (how
many tables it carries). `licenses` and `derived_from` appear only when the
package declares them - the index records, it does not invent. Packages are
ordered by name and version and no timestamp is written, so re-indexing an
unchanged directory produces identical bytes.

A directory that holds a `datapackage.json` is indexed as a single package;
otherwise each child directory that holds one is indexed. Child directories
without a manifest are skipped, but a package that exists and cannot be pinned -
one with no `version`, or a `datapackage.json` that is not valid JSON - is an
error, not a silent omission.

### viaf

Search VIAF for authority clusters matching a name.

```
genealogy viaf [--manifest MANIFEST] [--timeout TIMEOUT] [--database DATABASE] name
```

| Argument/Flag | Description |
|---------------|-------------|
| `name` | the name to search for, e.g. `William Waugh` (positional, required) |
| `--manifest MANIFEST` | path to the manifest |
| `--timeout TIMEOUT` | override the manifest timeout |
| `--database DATABASE` | path to the DuckDB database |

### gnd

Look up one person's name in the GND authority file and load candidates.

```
genealogy gnd [--manifest MANIFEST] [--timeout TIMEOUT] [--size SIZE] [--database DATABASE] person_id
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_id` | the person to look up (positional, required) |
| `--manifest MANIFEST` | path to the manifest |
| `--timeout TIMEOUT` | override the manifest timeout |
| `--size SIZE` | override the manifest's page size |
| `--database DATABASE` | path to the DuckDB database |

### geonames

Resolve place strings to coordinates via the GeoNames bulk dump.

```
genealogy geonames [--manifest MANIFEST] [--database DATABASE] [person_id]
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_id` | optional person id; when given, resolve only that person's places |
| `--manifest MANIFEST` | path to the manifest |
| `--database DATABASE` | path to the DuckDB database |

Place strings are matched by walking the tier ladder the manifest declares
(`schema.tiers`), strictest first, stopping at the first rung that yields exactly one
candidate: name+state+county, name+state, name+county, then the bare name. A rung is
skipped entirely when it would drop a part of the string that *did* resolve — the state
the string names is the anchor, and a rung that discards it is looking at a different
place. A place that no rung can resolve uniquely is recorded as skipped with the reason,
never guessed.

The run reports which rung each match came from. This is a real run over a 402-place
GEDCOM (a personal file, 2026-11-06; before the ladder the same file resolved 260 rows
and 800 of 1,192 place references):

```
geonames: resolved 271 place(s), skipped 131
  resolved by tier:
     260  name_admin1_admin2
      11  name_admin1
  skipped by reason:
      81  name not found in GeoNames
      32  place is outside the loaded country dump
      16  ambiguous: more than one candidate
       2  place string has no usable name
```

The whole measured gain is the drop-the-county rung, and the two rungs below it are
inert on this codebase: an unresolved state contributes no constraint to the strict
lookup, so "name + county" there *is* the strict lookup, and "name only" is what the
strict lookup already does for a string that names no subdivision at all. Only a string
whose state resolved but whose county did not match has anything left to recover, which
is the rung that fires. The ambiguous count rose from 14 to 16 for the same reason the
recovery happens: a rung that finds several candidates is more informative than one that
found none, and the reason string names the rung they appeared at.

Each rung carries its own label, and the assertion stores it: an exact match is
`geonames_place_resolution` with confidence `asserted`, and a fallback is a distinct
method with confidence `inferred`, so a report can tell the two apart. The rung names,
the order they run in, and their labels are declared in
`sources/global/geospatial/geonames.yaml`, not in code.

### place

Show one place's identifiers and links, or list the places.

```
genealogy place [--database DATABASE] [place_id]
```

| Argument/Flag | Description |
|---------------|-------------|
| `place_id` | omit to list every place and its identifiers |
| `--database DATABASE` | path to the DuckDB database |

### resolve-place

Run a place join recipe and propose candidates (never links them).

```
genealogy resolve-place [--recipe RECIPE] [--database DATABASE]
```

| Flag | Description |
|------|-------------|
| `--recipe RECIPE` | path to the recipe YAML |
| `--database DATABASE` | path to the DuckDB database |

### place-candidates

List place equivalences awaiting a decision.

```
genealogy place-candidates [--propose] [--decision {pending,accepted,rejected}] [--database DATABASE]
```

| Flag | Description |
|------|-------------|
| `--propose` | propose candidates from shared identifiers first (deterministic, offline) |
| `--decision {pending,accepted,rejected}` | filter by decision state (default: `pending`) |
| `--database DATABASE` | path to the DuckDB database |

### decide-place

Accept or reject a place candidate; accepting writes the `place_link`.

```
genealogy decide-place [--source-id SOURCE_ID] [--database DATABASE] candidate_id {accept,reject}
```

| Argument/Flag | Description |
|---------------|-------------|
| `candidate_id` | the candidate to decide (positional, required) |
| `{accept,reject}` | the decision (positional, required) |
| `--source-id SOURCE_ID` | who is asserting the link; required to accept |
| `--database DATABASE` | path to the DuckDB database |

### ohm

Resolve a place name as of a date through OpenHistoricalMap.

```
genealogy ohm --date DATE --bbox BBOX [--manifest MANIFEST] [--database DATABASE] [--timeout TIMEOUT] place
```

| Argument/Flag | Description |
|---------------|-------------|
| `place` | the historical place name, as the source spells it (positional, required) |
| `--date DATE` | the year the place is being resolved as of, e.g. `1852` (required) |
| `--bbox BBOX` | bounding box to search, as `minlat,minlon,maxlat,maxlon` (required) |
| `--manifest MANIFEST` | path to the manifest |
| `--database DATABASE` | path to the DuckDB database |
| `--timeout TIMEOUT` | override the manifest's Overpass timeout in seconds |

### nyc-burials

Search NYC Hart Island burial records for one person.

```
genealogy nyc-burials [--manifest MANIFEST] [--date-start DATE_START] [--date-end DATE_END] [--timeout TIMEOUT] [--database DATABASE] person_id
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_id` | the person to search for (positional, required) |
| `--manifest MANIFEST` | path to the manifest |
| `--date-start DATE_START` | narrow the search to deaths on or after this date (`YYYY-MM-DD`) |
| `--date-end DATE_END` | narrow the search to deaths on or before this date (`YYYY-MM-DD`) |
| `--timeout TIMEOUT` | override the manifest timeout |
| `--database DATABASE` | path to the DuckDB database |

### freebmd

Search FreeBMD for civil registration index entries for one person.

```
genealogy freebmd [--manifest MANIFEST] [--timeout TIMEOUT] [--database DATABASE] person_id
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_id` | the person to search for (positional, required) |
| `--manifest MANIFEST` | path to the manifest |
| `--timeout TIMEOUT` | override the manifest timeout |
| `--database DATABASE` | path to the DuckDB database |

### usgenweb

Search the USGenWeb Archives for transcription pages naming one person. The search returns
a link and a title, not the burial line the name sits in, so each hit is written as a
`name_lead`: a page to open and read, never a citation.

```
genealogy usgenweb [--manifest MANIFEST] [--timeout TIMEOUT] [--database DATABASE] person_id
```

| Argument/Flag | Description |
|---------------|-------------|
| `person_id` | the person to search for (positional, required) |
| `--manifest MANIFEST` | path to the manifest |
| `--timeout TIMEOUT` | override the manifest timeout |
| `--database DATABASE` | path to the DuckDB database |
