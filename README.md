# Origin Tree

> **Working name.** "Origin Tree" is provisional, not the final product name. The CLI is
> `genealogy`. No domains are bought and no trademark clearance has been run while the name is
> provisional.

A genealogy data layer that keeps provenance on every assertion. Take a GEDCOM (or a society's
spreadsheet export), land it in canonical tables where every fact carries the record it came
from, join it against open sources, and emit a report you can check line by line.

This repository contains **recipes, not datasets**. Source files stay where their licences live
and are fetched at build time — which is also why the GPL-3.0 demo GEDCOM is not vendored here.

## The promise

Bring your data in and take it out whenever you like: every table and every citation, in open
formats, runnable on your own machine. The public knowledge never goes behind a paywall.

## Status

The catalog holds 57 catalogued sources. **A guardrail check fails the build if that number and
`sources/` disagree**, so the sentence cannot go stale.

Walking skeleton. The canonical tables are authored as Pydantic models and emitted as SQL DDL;
`genealogy init` creates a local DuckDB database and applies them; `genealogy ingest` loads a GEDCOM
into those tables as one assertion per fact; `genealogy person <id>` prints every claim about a
person with the source record it came from. `genealogy link` records that two person ids are the
same individual, so a second dataset can attach evidence to a person it did not introduce. Persons
and events carry no `source_id` — they are derived from assertions, which is what makes that merge
possible without arbitrating ownership. External identifiers (`genealogy identify`) and join recipes
(`genealogy resolve`) propose candidate equivalences; a candidate is never a merge, and only a human
decision (`genealogy decide`) turns one into a link. Places work the same way and for the same
reason: `genealogy place-candidates --propose` proposes `place_candidate` rows and only
`genealogy decide-place … accept --source-id …` writes a `place_link`.

Newspaper mentions are the first end-to-end citation from an outside source: `genealogy chronicling
<id>` searches the Library of Congress's Chronicling America collection across a ±2-year window,
keeps only pages whose OCR actually contains the name, and records each as a `record` row (with
`record_kind: newspaper_page`) plus a `person --mentioned_in--> record` assertion (`inferred`).
`genealogy person <id>` prints the snippet and a clickable LOC URL. A name match is not an identity,
so it never writes a `person_link`.

The generic search engine (`genealogy search <id> --source <source_id>`) extends this to other
catalogued sources. The Internet Archive adapter searches the advancedsearch endpoint (keyless) for
items whose metadata names the person, and records each as a `record` row with `record_kind: book`.
The NARA Catalog adapter searches the API v2 endpoint (requires a free API key, 10,000 queries/month)
for archival descriptions that name the person, and records each as a `record` row with
`record_kind: archival_description`. Both adapters post-filter the results to keep only records
whose searchable text actually contains the name, and both refuse cleanly when a required key is
missing. The engine is manifest-driven: adding a searchable source is a data change (a `search:`
block in the manifest) rather than a code change.

A generic search hit is a **name lead, not a citation**. The engine matches the name in the source's
own index and reads nothing further, so the claim it writes is the weak one
(`person --name_lead--> record`), rendered in its own report section with a note saying what it is.
Purpose-built adapters that actually read the record — Chronicling America's word-coordinate check,
FreeBMD's registration index, the Hart Island burial records — assert `mentioned_in` instead, because
that is a claim about an artifact they opened. `genealogy leads` lists the queue, `genealogy
accept-lead` promotes one to a mention once a human has looked at it, and `genealogy reject-lead`
records the rejection as `name_lead_rejected`. Neither decision deletes the row: the claim keeps the
`assertion_id` it was written with, so the next search run collides with a reviewed row instead of
asking a human to judge the same artifact again, and a rejection renders nowhere at all. Nothing here
is counted as a citation until someone has read the artifact, which is the whole point: a name match
that renders like evidence reads as proof.

Two failure modes in a new mapping are silent, so the engine refuses them instead of reporting an
empty result. A parameter placeholder it cannot fill (`{row_cap}` left unsubstituted) raises: the
Internet Archive answers such a request with a well-formed envelope reporting 701 matches and zero
documents, which reads exactly like "this person is not in the collection". And when the manifest
declares `total_path`, a response that reports matches while returning none raises, because that is a
wrong `results_path` — the likeliest mistake in a new mapping. Neither guard is a substitute for a
live run: the Internet Archive mapping was verified live on 2026-10-28 (42 records and 42 mentions
for one name, second run a no-op), while the NARA `results_path` and `total_path` are still from the
API documentation, since no key exists yet. The first keyed run is the check, and it will fail loudly
rather than quietly.

NYC's Hart Island burial records are a second outside source with its own record kind: `genealogy
nyc-burials <id>` searches the DOC Hart Island Burial Records dataset on the NYC Open Data portal by
surname, optionally narrowed by a death-date window, and records each hit as a `record` row
(`record_kind: archival_description`) plus a `person --buried_at--> record` assertion (`inferred`).
Hart Island is New York City's potter's field — burials of unclaimed and unidentified people, mostly
from the 1980s onward. The report renders a dedicated section whose note says plainly that a match
here is **not** independent confirmation of a death the tree already has; it is the same event seen
from a municipal burial record, and every match against a 19th-century tree is a false match waiting
to happen. The dataset redacts the identities of fetal remains and the adapter does not undermine
that redaction: no re-identification attempts, nothing joined against death certificates.

The Wikidata adapter imports entities whose P31 (instance of) includes Q5 (human) as person rows; entities with a P31 that does not include Q5 become place rows with coordinates (P625) and parent place (P131) when the parent is also in the batch. Entities with no P31 at all are skipped with a reason. Referenced places (from P19/P20 claims) are fetched with their coordinates when available, so stub place rows are not coordinate-less.

Authority files are a third kind of outside source, and a different kind of claim: `genealogy gnd
<person_id>` searches the German National Library's authority file through the lobid JSON API and
`genealogy viaf <name>` searches VIAF's cluster index. Both write candidate `person_identifier` rows
and assertions and **never** a `person_link` — an authority record that shares a name is a candidate
for a human to accept or reject with `genealogy decide`, not a decision the machine makes. Neither
covers ordinary people: VIAF aggregates other agencies' records and reaches only the notable, and
GND's coverage is German-language publishing and institutions. A miss in either is evidence about
the source, not about the person.

Places also resolve against the GeoNames gazetteer (`genealogy geonames [<person_id>]`), which reads
the keyless bulk dump (CC-BY-4.0) that `make fetch-geonames` downloads into `.cache/geonames/`, and
writes `has_coordinate` assertions against existing place rows — it never invents a place. The
citation carries the GeoNames record URL, because CC-BY-4.0 requires attribution. When several
records match a place name at the same specificity ("Alexandria, Virginia, USA" matches two), the
adapter writes nothing and says which candidates it found rather than choosing one: a wrong
coordinate silently poisons the proximity signal that identity resolution depends on.

`genealogy ohm "<place>" --date <year> --bbox <minlat,minlon,maxlat,maxlon>` asks the other question —
not where a name is now, but where it was, and which historical feature held it. It queries
OpenHistoricalMap's Overpass interpreter (keyless, CC0), whose response carries its own licence line,
and writes one `place` row per matching element with the element's own `start_date`/`end_date` kept as
the strings the source wrote — `ca. 1850` is the evidence, and parsing it into 1850 would be a claim
OHM did not make. Each row gets a `has_coordinate` assertion citing the element URL, so a report opens
the map feature rather than a modern gazetteer entry. **A miss is reported as a miss:** Overpass
compares dates as strings, so a feature dated `ca. 1850` is invisible to a filter at `1850`, and the
adapter says "no OHM feature matched this name in this window at this date" — never "this place did not
exist", and never a silent fallback to present-day coordinates. The bbox is required because Overpass
has no sensible global default and no geography lives in the code. It proposes no link between an OHM
place and a GEDCOM place string: how a historical place and a record's place text become one place is
decision 16, and it is answered in the same direction as the person flow. Each OHM row states the
element it is known by (`place_identifier`: `openhistoricalmap` = `node/2124708242`, the type included
because an OHM id means nothing without it).

Place matching is a recipe, exactly as person matching is: the rules live in `joins/place/*.yaml` and
the code reads them, so tuning a threshold is a data change rather than a code change.

* `joins/place/exact_identifier.yaml` — two rows carrying the same identifier under a declared scheme
  are the same place, proposed at score 1.0. Only globally unique systems are listed (a GEDCOM xref is
  unique inside one file, so two sources both holding `@I1@` are strangers, not one place).
* `joins/place/scored.yaml` — fuzzy names, overlapping validity windows, nearby coordinates. Its
  numbers are **the person rule's numbers**, by decision D7 ("start with using the same as person
  rules"): name similarity ≥ 0.85, validity windows within 2 years, coordinates within 25 km, weights
  0.5/0.3/0.2, emit at 0.7. Every present signal must pass its own gate; absent signals are skipped
  and named in the evidence rather than counted against the pair. The recipe file records the measured
  limit of that reuse, in both directions: a record's free-text place and a gazetteer name can differ by
  an administrative hierarchy ("Wilkesboro" vs "Wilkesboro, Wilkes County, North Carolina" = 0.408),
  which the person gate cannot see at all; and the gate is loose enough to propose two different towns
  whose names differ only by a directional prefix (on the demo database the first candidate it proposes
  is "Wilkesboro" vs "North Wilkesboro" at 0.923, with no dates or coordinates to constrain it). A
  place-specific name rule - compare the leading component, and decide whether one signal may ever be
  enough - is a threshold decision, so it is recorded rather than invented here.

`genealogy place-candidates --propose` runs both recipes, deterministic first, and `genealogy
resolve-place --recipe joins/place/scored.yaml` runs one. Both are offline (no network, no model), both
only write `place_candidate` rows, and both leave a pair alone once a person has decided it — a
rejection sticks. A person decides with `genealogy decide-place <id> accept --source-id <who>`, which is
the only thing that writes a `place_link`.

`genealogy freebmd <person_id>` queries FreeBMD's 1990s-style CGI search form for England and Wales
civil registration index entries (keyless, 2s between requests, 50-row cap). A hit is an *index
entry* and the citation says so: it proves a registration was recorded, not who the person was, and
it carries nothing finer than the registration district — no parents, no exact date, no certificate.
It therefore gets the weakest confidence the schema allows (`inferred`). The HTML parser reads
columns by their header names and fails loudly if FreeBMD reorders them, rather than silently
writing district names into a volume column.

VIAF (the Virtual International Authority File) clusters authority records for the same person across national libraries. `genealogy viaf <name>` searches VIAF for matching clusters, writes the cluster id as a `person_identifier` and each name form (preferred and alternate) as a `person_name` plus a `has_name` assertion. Like GND, VIAF covers notable people only; a miss is not evidence about an ordinary person. VIAF aggregates records from other agencies (LC, DNB, BNF, ...); the licence of the underlying record is not automatically VIAF's, so the adapter cites the VIAF cluster, not the constituent source.

**Database rebuild note (2026-10-27):** The place id hash changed from `_hash("place", qid)` to `_hash("place", source, qid)` for consistency with the ingested-place path. Existing databases created before this change hold place rows under the old ids; re-running the adapter writes new ids and `ON CONFLICT DO NOTHING` does not see them as the same row, so every referenced place duplicates. Rebuild the database (`rm <path> && genealogy init --database <path>`) to deduplicate. This is a one-time cost; the new hash is stable going forward.

**Database rebuild note (2026-10-28):** The `page` table was renamed to `record` to honestly reflect that it holds any source artifact that can carry a mention (newspaper pages, books, archival descriptions, ...), distinguished by a `record_kind` column. Column names were also renamed for honesty: `page_id` → `record_id`, `page_url` → `record_url`, `publication_date` → `record_date` (for a newspaper page it is the issue date), `resource_id` → `record_key` (the source's own identifier). Existing databases created before this change still have the old `page` table. `genealogy migrate` upgrades one in place: it renames the table and its columns, adds missing columns, and rebuilds tables that lack a primary key so the key can be declared. It runs in a single transaction and refuses rather than inventing a value when a new NOT NULL column needs one - supply that value with `--set table.column=value`. Rebuilding from scratch (`rm <path> && genealogy init --database <path>`) remains the honest path for a throwaway database.

The deliverable is the report: `genealogy report <id>` renders one person's claims as an
evidence-linked timeline in Markdown (`--format html` gives a self-contained page, `--out` writes to a
file). Every line carries the source and record pointer its assertion names, and events sort by
parsed date — an unparseable date sorts last rather than pretending to be the earliest event.

The derived dataset travels as a Frictionless Data Package: `genealogy export <dir>` writes one CSV
per canonical table plus a self-describing `datapackage.json` and a short `README.md`; `genealogy
import-package <dir> --database <path>` loads it back into a fresh DuckDB. Exports are byte-
identical across runs (rows sort by primary key, no timestamps or host names in the manifest), so a
round-trip through the package produces the same `genealogy report <id>` output as the source
database. The assertion table is part of the package — without it, the provenance the whole product
rests on would not survive the trip.

Reading claims out of the text is a separate, human-reviewed step. A file under `reviews/` lists
what was extracted from one source record, the sentence each claim rests on, and leaves every claim
`pending`; nothing in that directory is loaded into the database automatically. The first example is
the 1852 obituary of William Pitt Waugh: place and event claims plus one relationship in the broad
sense (the Masonic Fraternity followed the remains), and no named relatives — kin links need an
obituary that names them.

Ingest is idempotent: the canonical tables carry primary keys and inserts use `ON CONFLICT DO
NOTHING`, so re-running an adapter does not duplicate rows. Note that `CREATE TABLE IF NOT EXISTS`
means an existing database does not gain the keys — rebuild rather than migrate.

The catalog has grown: fifty-seven source descriptors exist, grouped by country and kind. Eighteen
are open, thirty carry terms nobody has read yet, and nine are viewable but not redistributable
(the UK census via Findmypast, Find a Grave, FamilySearch, the British Newspaper Archive,
ScotlandsPeople, Fold3, the 1939 Register, Newspapers.com, and WikiTree — whose terms were read on
2026-10-30 and forbid exactly this use: non-commercial only, no collecting WikiTree IDs, no copy
beyond a personal research inquiry, no caching). Every descriptor either points at
where the data is or declares plainly that there is no online endpoint, and every one states what
its licence actually allows; none vendors a record. That mix is the point — the catalog records why
a source cannot ship, not only the ones that can.

**Where a provider's terms and its observed behaviour disagree, the terms govern.** A manifest's
`licence`, `auth` and access notes record what the provider *documents*, never what a request happened
to get away with. An endpoint that answered a keyless query is not evidence that access is granted, and
a page that loads without a login is not evidence that reading it is permitted; the stricter reading
wins, every time. Where the difference is worth knowing it is recorded as an observation — never as a
grant, and never used to widen what the manifest claims it may do. A catalog that treats a live request
as permission is a workaround with a metadata layer on top, which is the opposite of the point.

Four of the fifty-seven declare `urls: []` on purpose. Vermont's cemetery records, land records, archival
holdings and vital records are read in a town clerk's office or ordered as a certified copy; there is
no search page to probe, so the entry records `unknown` — "nothing to check", which is a different
claim from `ok`. The overseeing agency's homepage deliberately does not stand in for the endpoint: it
answers HTTP 200 and holds no records, so declaring it would buy a green badge over an empty source.
A fifth source is `unknown` for a different reason — an endpoint a bare request cannot query — and a
sixth joined it the same day, when TNA Discovery's read API was declared instead of described. The
probe rules below state both in full.

Every URL in a manifest says what it is. `acquisition.urls` is a list of `{url, type}` entries, and
`type` is one of four words: `api` (answers a program with structured records), `query_endpoint`
(answers only when asked a question — a bare request is refused), `download` (serves files for bulk
retrieval), or `landing_page` (a page written for a person). A bare URL string was
allowed until the catalog proved why that fails: it called the GLO records host an `api` source and
the nightly probe gave it a healthy badge for answering 200, when the URL it declares is a search
page and no machine-readable endpoint exists behind it. The badge was true and the claim beside it
was false. With the type declared, an adapter asks for a queryable URL and gets a refusal naming what
the manifest actually declares rather than silently fetching HTML and finding nothing — and a row
that reads `declared=api urls=landing_page` shows the disagreement instead of hiding it. The set is
closed on purpose: a free-text field would collect "search page", "API" and "endpoint" for the same
thing, and a consumer cannot branch on prose. `api` and `query_endpoint` are separate words because
they differ in what a *bare* request proves, which is exactly what the nightly probe measures: a
2xx from an `api` URL means records are reachable, while a `query_endpoint` cannot be tested without
sending a query, so the probe records it `unchecked` (`unknown`) rather than a verdict it did not
earn. At most one of the two may be declared, because an adapter queries one endpoint.

The catalog's job is to say where records live; an adapter's job is to read them. `genealogy
backlog` is what compares the two: it lists every manifest that neither a named adapter nor the
generic search engine serves — most of them — and ranks those entries in tiers, reading the probe
index instead of the network so it is free and offline to run. Each entry carries the licence the
manifest declares, the auth it declares, the acquisition method it declares, and the probe's verdict
on its declared URL. **The order is a judgement, not a measurement, and it is deliberately
categorical**: a tier is a category, so there are no weights or thresholds to mistake for findings.
It also says what it cannot tell you — a probe answers for the URL the manifest declares, and a
manifest that declares a landing page rather than a data endpoint will answer here without any
machine-readable endpoint existing. `--method api` narrows to manifests claiming an API.

A tier-2 fetchability probe (`genealogy probe`) HEADs every URL declared in the source manifests
and writes `catalog/index.json` with a per-source freshness signal. **A GitHub Action runs it every
night** ([`.github/workflows/probe.yml`](.github/workflows/probe.yml), 06:17 UTC) and publishes the
answer to the `probe` branch as `probe/summary.md` (readable) and `probe/index.json` (the raw
per-URL result), so a reader can see yesterday's verdict without running anything: `git fetch origin
probe && git show origin/probe:probe/summary.md`. The job stays green when a source fails and raises
an annotation instead — a nightly red run would train its reader to ignore red. About a minute a run,
inside the free Actions allowance. If the publish step ever fails on permissions, set *Settings →
Actions → General → Workflow permissions* to read and write, which is what lets the job push its own
branch. `python3 scripts/probe_summary.py catalog/index.json [--strict]` renders the same report
locally.

A dead URL visibly demotes its
entry's freshness badge to `failed` instead of silently breaking a build; a source with no URLs or
an unparseable manifest is recorded as `unknown`. **What counts as dead matters:** a 404 or 410 is a
dead endpoint and demotes the entry, while 401/403/429 mean the host answered and access is merely
gated or rate-limited, so those stay live with the reason recorded; and when the manifest itself
declares `auth:` (a key or login is required by design), a 400 counts as that gate rather than a
failure — Europeana answers 400, not 401, to an anonymous request, and demoting it would libel a
working source. **A 400 from a URL the manifest types `query_endpoint` is the third case, and it is
neither live nor dead:** that type means an endpoint which answers only when asked a question, so a
bare request that comes back 400 tells the probe nothing — Overpass answers 400 to a bare request
and 200 to a query, TNA Discovery answers 400 to a bare GET and 200 JSON to a search term, and
Internet Archive's scrape API answers 400 "Missing query" — and the URL is recorded `unchecked`
while the source's freshness stays `unknown`. It cannot earn `ok`, because nothing answered with
records, and 404/410/5xx still demote, because a declared type does not excuse a wrong path. A 400
from an `api` URL, by contrast, demotes: `api` promises that a program gets records back, so an
endpoint that refuses a bare request has the wrong type on it, and the fix is one word in the
manifest. `unknown` therefore means "the probe could not
test this source", which covers no URLs declared and an endpoint a bare request cannot query alike —
it is never a synonym for fresh. Treating every 4xx as "reachable,
therefore fine" is how a 404 landing page ends up wearing a fresh badge. Restricted sources are probed
like any other URL — the licence restricts redistribution of data, not a HEAD request — and no page
body is ever downloaded: a 403/405/501 from HEAD falls back to `Range: bytes=0-0`, one byte.

Nothing here is useful to a genealogist yet, but the provenance spine works end to end.

## Guardrails

`uv run python scripts/checks.py` enforces the repo's invariants mechanically (registered
tables, manifest licences, candidate-only recipes, no hardcoded endpoints, parameterized
SQL, print discipline, a test file per module). `--full` adds ruff, pytest and three checks
that rebuild a database:

- **A `search:` block supplies the whole engine contract** — `url`, `params`, `results_path`,
  `record_kind`, `fields` with `record_key` and `title`, and a link (`fields.url` or
  `url_template`), plus no placeholder outside `{name}`, `{row_cap}`, `{year_start}`,
  `{year_end}`. A missing key is otherwise a `KeyError` after the network request, and an
  unfilled placeholder is sent literally and answered with zero results.
- **Every manifest path a module or docstring names exists** — an adapter's default manifest
  is a claim; a rename leaves it false until the first invocation.
- **The demo reproduces and ingest is idempotent** — the cached GEDCOM is ingested twice
  (row counts and person ids must not move) and the report is rendered fresh and compared
  byte for byte against the committed `demo/report.md` and `.html`. A committed artifact that
  describes an older repo fails the push.
- **The demo report renders inside a stated ceiling** — 2.0s per render, against a measured
  0.43s baseline. The probe is not timed: it needs the network and one request per declared URL.

Two checks exist because the failure they catch is silent rather than loud. **Manifests are
validated against the fields the tooling reads** — an `acquisition.urls` key that is missing
makes a source invisible to the nightly probe, so a dead source would keep a healthy badge;
`urls: []` is allowed, but only with an `acquisition.note` saying why nothing is checkable,
so an empty list reads as a stated fact rather than an unfinished entry. Each URL entry must be a
mapping carrying `url` and a `type` from the closed set — a bare string or an unknown type is
refused at the manifest, because every reader downstream branches on `type` and would otherwise
fail somewhere far from the file that caused it. And **the README is
checked against the CLI and the catalog** — every subcommand in `genealogy --help` must be
documented and the stated source count must equal the number of manifests, so "README reflects
repo state" is a gate instead of a habit.

**A claim in `reviews/` has to be about the person the file names.** A reader can quote a
page perfectly and still attach the sentence to the wrong person — on a multi-column
newspaper page the OCR string order interleaves the columns, so a neighbouring death notice
arrives inside the subject's obituary. That happened here: one claim quoted a stranger's
Masonic funeral, verbatim. So a claim whose quote names no part of the subject must sit
within 40 words after a place where the page names them **as a name** — the surname, written
with a capital — and a page that repeats a phrase is scanned for every occurrence of it, so a
quote in the masthead and again in the body is not reported as misplaced. See
`reviews/README.md` for what the rule deliberately does not catch. The check reads the derived
OCR text committed beside each review file, never the network.

A fresh clone must enable the hooks once:

```bash
git config core.hooksPath .githooks
```

`AGENTS.md` is the contract for anyone changing this repo: the invariants, the rules no
check can enforce, and the review step before pushing.

## Quickstart

```sh
make demo          # fetch the demo GEDCOM, run the pipeline, render the report (offline)
make demo-online   # same, plus newspaper mentions and the Wikidata beat (needs network)
make check         # run the test suite plus every guardrail in scripts/checks.py
```

`make demo` is the whole thing as one command: it fetches the Waugh family
GEDCOM (GPL-3.0, from the tidygedcom R package, pinned by URL and sha256),
initialises a DuckDB database with the canonical schema, ingests the GEDCOM as
one assertion per fact, and renders an evidence-linked timeline in both
Markdown and HTML into `demo/report.md` and `demo/report.html`. No cloud
account, no API key, no network beyond the one fetch. The outputs are committed
to the repo so you can read them without running anything; see
[`demo/README.md`](demo/README.md) for what they show and what they
deliberately do not.

`make demo-online` runs the offline demo first, then adds the networked beats:
Chronicling America newspaper mentions with clickable LOC URLs, and the Wikidata
beat against the four place QIDs the demo person's events name. The adapter
imports entities whose P31 (instance of) includes Q5 (human) as person rows;
the four place QIDs become four place rows with coordinates and parent place
links. The outputs are `demo/report-online.md` and `demo/report-online.html`,
also committed. See [`demo/README.md`](demo/README.md) for what is pinned and why.

## Build

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run genealogy --help
uv run genealogy init --database genealogy.duckdb
uv run genealogy ingest --gedcom path/to/file.ged --source-id my-gedcom
uv run genealogy persons                          # list ids
uv run genealogy person <id>                      # every claim, with its source
uv run genealogy report <id>                      # evidence-linked timeline (Markdown)
uv run genealogy report <id> --format html --out person.html   # or a standalone page
uv run genealogy link <id> <id> --source-id curator:you   # these two are one person
uv run genealogy chronicling <id>                  # cite newspaper mentions (LOC, ±2 years)
uv run genealogy search <id> --source internet_archive   # search Internet Archive for books/items
uv run genealogy search <id> --source nara_catalog       # search NARA Catalog (needs NARA_API_KEY)
uv run genealogy wikidata Q42                     # fetch Wikidata entities as assertions
uv run genealogy viaf "William Waugh"              # search VIAF for authority clusters
uv run genealogy identify <id> --scheme wikidata --value Q42 --source-id curator:you
uv run genealogy resolve                           # propose candidate equivalences
uv run genealogy candidates                        # review them
uv run genealogy decide <candidate_id> accept --source-id curator:you
uv run genealogy place                            # list places, with the identifiers each is known by
uv run genealogy place <place_id>                  # one place: identifiers, links, pending candidates
uv run genealogy resolve-place                     # propose place equivalences (scored recipe)
uv run genealogy place-candidates --propose        # propose from every shipped place recipe, then list
uv run genealogy decide-place <candidate_id> accept --source-id curator:you
uv run genealogy leads                              # name matches that are not evidence yet
uv run genealogy leads --person <id> --source wikipedia   # scope the queue
uv run genealogy accept-lead --person <id> --record <record_id> --source wikipedia   # promote
uv run genealogy reject-lead --person <id> --record <record_id> --source wikipedia   # record a rejection
uv run genealogy export ./derived-package           # write the derived dataset as a Frictionless package
uv run genealogy import-package ./derived-package --database fresh.duckdb   # load it back
uv run genealogy probe                              # HEAD every source URL, write catalog/index.json
uv run genealogy probe --dry-run                    # list what would be probed, no network
uv run genealogy probe --out catalog/index.json     # override the output path
uv run genealogy backlog                            # catalogued sources no adapter or search engine serves
uv run genealogy backlog --method api               # narrow to manifests that declare an API
uv run genealogy backlog --limit 10                 # the top of the ranked list only
uv run genealogy schema | head        # the DDL, as text
uv run genealogy migrate --database genealogy.duckdb        # upgrade an old database in place
uv run genealogy migrate --database genealogy.duckdb --set record.source_id=legacy-unknown
uv run pytest
```

## Layout

```text
src/genealogy/        the Python package
  models.py           canonical schema, authored as Pydantic models
  schema.py           SQL DDL generated from those models, plus PRIMARY_KEYS
  chronicling.py      Chronicling America newspaper-mention adapter
  search.py           generic, manifest-driven record search engine
  probe.py            tier-2 fetchability probe (HEADs every source URL)
  report.py           the evidence-linked timeline renderer (Markdown and HTML)
  cli.py              the genealogy command line
tests/                schema drift guard and model round-trips
sources/              one YAML per source dataset, grouped <country>/<kind>/
schemas/              per-source field mappings
transforms/           normalisation logic
joins/                join recipes and identifier bridges
pipelines/            end-to-end pipelines
examples/             worked examples on public data
reviews/              extracted claims awaiting a person's accept/reject
catalog/              generated catalog artifacts (index.json from `genealogy probe`;
                      regenerated per run and gitignored, since it carries a timestamp)
skills/               contributor guides, starting with source-descriptor-yaml
scripts/              guardrails and dev tooling (not part of the package)
site/                 generated status page (gitignored; rebuilt on request)
```

## Status page

`scripts/status.py` renders one self-contained HTML page from real repo state: git
branch and dirty files, plan tasks parsed from the wiki plan, the source catalog counted
by licence status, the newest nightly probe snapshot, the adapter list, and the last run
of pytest and the guardrails. It invents nothing; a section it cannot read says so.

The page opens with **Awaiting your call**: the decisions only Josh can make, taken from the
plan's own `## Awaiting a decision from Josh` table, each with the detail in full and either a
command to run or a link to the file. A file is linked only when it is committed and pushed,
because a link to something the remote does not have 404s for its one reader. The task list is
scanned as well, so a row that says "awaiting Josh's review" without being moved into that table
still appears, under the rows above. When nothing is pending the section says so rather than
disappearing.

```bash
uv run python scripts/status.py            # writes site/status.html
uv run python scripts/serve_status.py      # serves it on 0.0.0.0:8765, regenerating when stale
```

`scripts/keep_status_server.sh` starts the server only when the port stops answering, so a
cron tick keeps it up without stacking duplicate processes. `--fast` skips pytest and the
guardrails when you want the page in under a second.

## Licence

Code is Apache-2.0 (see [LICENSE](LICENSE)). The catalog and any data this project publishes are
CC0 1.0. Demo datasets keep their own licences and are never vendored here.

## Why "Origin Tree"

An origin tree is the graph of every line of descent from a common ancestor — the shape this data
layer is built to hold. The name is provisional while the product is still finding its shape.
