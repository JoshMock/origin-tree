# Canonical schema reference

The canonical schema is authored as Pydantic models in `src/genealogy/models.py`. SQL DDL is generated from those models by `src/genealogy/schema.py`. A test asserts every model field appears in its table's DDL, so adding a field without regenerating fails the test run.

## Design principles

- **Dates carry their precision.** `event.date_start` / `date_end` hold ISO-ish values (`YYYY`, `YYYY-MM`, `YYYY-MM-DD`) and `event.date_precision` records the form the source used. An unrecognised GEDCOM form is kept verbatim in `date_start` and flagged `unparsed`, never silently read as ISO. `person.birth_date` / `death_date` stay the original text, because a person's row is an assembly of claims rather than a parsed fact.
- **Person and Event are derived.** Neither carries a `source_id`. Provenance lives on `Assertion`, always. This is what makes multi-source merging possible.
- **Time windows are part of the key.** `person_name` and `relationship` carry `valid_from` / `valid_to` and both columns sit in their primary keys, so the same name or edge recorded for two different periods stays two rows.
- **Empty string means unknown.** A non-nullable text field with a default of `""` means "unknown or unbounded". An empty string is a value the key can hold, where NULL could not be part of a key at all.

## Tables

Run `uv run genealogy schema` to see the current DDL. The schema has 14 tables.

### person

A person as a whole, independent of any single record's spelling.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `person_id` | TEXT | NOT NULL | Stable identifier; content-hashed |
| `canonical_name` | TEXT | NOT NULL | Display name; per-record spellings live in `person_name` |
| `sex` | TEXT | nullable | GEDCOM-style sex code: M, F, U |
| `birth_date` | TEXT | nullable | Original text as recorded, e.g. `23 FEB 1886` |
| `death_date` | TEXT | nullable | Original text as recorded |

Primary key: `person_id`

### person_identifier

An external identifier hanging off a local person.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `person_id` | TEXT | NOT NULL | The local person |
| `scheme` | TEXT | NOT NULL | Identifier system: `wikidata`, `familysearch`, `loc`, `viaf` |
| `value` | TEXT | NOT NULL | The identifier itself, e.g. `Q42` |
| `source_id` | TEXT | NOT NULL | Which source asserted this identifier |
| `created_at` | TEXT | NOT NULL | When the identifier was recorded |

Primary key: `(person_id, scheme, value, source_id)`

### person_link

An explicit claim that two person ids denote the same individual.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `link_id` | TEXT | NOT NULL | Content hash over `(person_a, person_b, source)` |
| `person_a_id` | TEXT | NOT NULL | First person |
| `person_b_id` | TEXT | NOT NULL | Second person |
| `method` | TEXT | NOT NULL | How the equivalence was established, e.g. `manual_curated` |
| `confidence` | TEXT | NOT NULL | `asserted`, `inferred`, or `conflicting` |
| `source_id` | TEXT | NOT NULL | Who asserts the link: a curator or a dataset |
| `source_record_id` | TEXT | nullable | Optional pointer into the asserting source |
| `created_at` | TEXT | NOT NULL | When the link was recorded |

Primary key: `link_id`

Pairs are stored in ascending id order so one link cannot be recorded twice in mirror image.

### match_candidate

A proposed equivalence between two person ids, awaiting a human decision.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `candidate_id` | TEXT | NOT NULL | Content hash over `(left, right, recipe)` |
| `left_person_id` | TEXT | NOT NULL | First person |
| `right_person_id` | TEXT | NOT NULL | Second person |
| `score` | DOUBLE | NOT NULL | 1.0 for an exact identifier match; scored recipes land lower |
| `method` | TEXT | NOT NULL | How the candidate was produced, e.g. `exact_identifier` |
| `evidence` | TEXT | NOT NULL | Why these two look like one person. Required: no silent candidates |
| `recipe_id` | TEXT | NOT NULL | Which join recipe produced this, so it can be re-run |
| `decision` | TEXT | NOT NULL | `pending`, `accepted`, or `rejected` |
| `created_at` | TEXT | NOT NULL | When the candidate was proposed |

Primary key: `candidate_id`

A candidate is never a link. The machine proposes; a person decides.

### person_name

One recorded spelling of a person's name, with the window it was used.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `person_id` | TEXT | NOT NULL | The person |
| `name` | TEXT | NOT NULL | The full name as recorded |
| `given` | TEXT | nullable | Given name |
| `surname` | TEXT | nullable | Surname |
| `prefix` | TEXT | nullable | Name prefix |
| `suffix` | TEXT | nullable | Name suffix |
| `valid_from` | TEXT | NOT NULL | Start of the window; `""` means unknown or unbounded |
| `valid_to` | TEXT | NOT NULL | End of the window; `""` means unknown or unbounded |
| `source_id` | TEXT | NOT NULL | Which source recorded this name |

Primary key: `(person_id, name, valid_from, valid_to, source_id)`

### place

A place that can change name and administrative parent over time.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `place_id` | TEXT | NOT NULL | Stable identifier |
| `name` | TEXT | NOT NULL | Place name |
| `latitude` | DOUBLE | nullable | Latitude |
| `longitude` | DOUBLE | nullable | Longitude |
| `parent_place_id` | TEXT | nullable | Parent place |
| `valid_from` | TEXT | nullable | Start of validity window |
| `valid_to` | TEXT | nullable | End of validity window |

Primary key: `place_id`

### record

A source artifact that can hold a mention.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `record_id` | TEXT | NOT NULL | Content hash over `(source_id, record_key)` |
| `source_id` | TEXT | NOT NULL | Which source the record came from |
| `record_kind` | TEXT | NOT NULL | `newspaper_page`, `book`, `archival_description`, etc. |
| `record_url` | TEXT | NOT NULL | URL to the record; clickable citation target |
| `title` | TEXT | NOT NULL | Title as the source records it |
| `record_date` | TEXT | nullable | ISO date when known; for a newspaper page it is the issue date |
| `snippet` | TEXT | nullable | OCR snippet or description excerpt with `[[tag]]` markers |
| `image_url` | TEXT | nullable | URL to an image of the record |
| `record_key` | TEXT | NOT NULL | The source's own identifier; stable join key |

Primary key: `record_id`

### source_record

A raw unit *inside* a source file that an assertion points at — for GEDCOM, one
level-0 `INDI` or `FAM` block. Deliberately separate from `record`: a `record`
is an external artifact a reader can open and whose URL is the clickable
citation, while a `source_record` is the unit a local file asserts from. Keeping
them apart means a GEDCOM block never has to invent a URL, and a newspaper page
never loses one. Each `FAM` block gets a row, and the `relationship` edges derived from it carry
assertions whose `source_record_id` points at that row.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `source_record_id` | TEXT | NOT NULL | Content hash over `(source_id, record_key)` |
| `source_id` | TEXT | NOT NULL | The source file this block belongs to |
| `record_kind` | TEXT | NOT NULL | `gedcom_individual` or `gedcom_family` |
| `record_key` | TEXT | NOT NULL | The file's own pointer, e.g. `@I1@` |
| `title` | TEXT | NOT NULL | Label as the source states it; defaults to empty |
| `record_url` | TEXT | nullable | Nullable on purpose: a block inside a file on disk has no address |
| `record_text` | TEXT | nullable | The block's raw lines, so its content survives without re-parsing |

Primary key: `source_record_id`

`record_url` is nullable because a synthetic `gedcom://` URL would resolve to
nothing. A source type with a genuine per-unit URL can fill it. The `record`
table's URL stays NOT NULL: an external artifact without an address is not
citable.

### citation

One edge between a claim and the source block that supports it. A citation is a
relationship, not a column on `assertion`: the same claim ("born 12 Jan 1820")
can be cited by a census, a family bible and a death certificate, and a single
column would silently keep only one of them. `source_record_id` points at the
level-0 `SOUR` block the file referenced, whose row carries the raw
`TITL`/`AUTH`/`PUBL` text. `page`, `quality` and `text` are GEDCOM's `PAGE`,
`QUAY` and quoted `DATA`/`TEXT`; all three are optional because a file may cite
a source without saying which page.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `citation_id` | TEXT | NOT NULL | Content hash over `(assertion_id, source_record_id, page)` |
| `assertion_id` | TEXT | NOT NULL | The claim being cited |
| `source_record_id` | TEXT | NOT NULL | The `SOUR` block row this citation points at |
| `page` | TEXT | nullable | GEDCOM `PAGE`: where in the source |
| `quality` | TEXT | nullable | GEDCOM `QUAY`: 0-3 as the file states it |
| `text` | TEXT | nullable | Quoted excerpt from `DATA`/`TEXT`, when present |

Primary key: `citation_id`

`record_kind` for a `SOUR` block row is `gedcom_source`; an inline citation that
names no pointer gets its own `gedcom_source_inline` row so an unusual file loses
nothing. A `citation` row always resolves to both an `assertion` and a
`source_record`.

### place_identifier

An external identifier hanging off a local place.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `place_id` | TEXT | NOT NULL | The local place |
| `scheme` | TEXT | NOT NULL | Identifier system: `wikidata`, `openhistoricalmap` |
| `value` | TEXT | NOT NULL | The identifier itself, e.g. `Q108438`, `node/2124708242` |
| `source_id` | TEXT | NOT NULL | Which source asserted this identifier |
| `created_at` | TEXT | NOT NULL | When the identifier was recorded |

Primary key: `(place_id, scheme, value, source_id)`

### place_link

An explicit claim that two place ids denote the same place.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `link_id` | TEXT | NOT NULL | Content hash over `(place_a, place_b, source)` |
| `place_a_id` | TEXT | NOT NULL | First place |
| `place_b_id` | TEXT | NOT NULL | Second place |
| `method` | TEXT | NOT NULL | How the equivalence was established |
| `confidence` | TEXT | NOT NULL | `asserted`, `inferred`, or `conflicting` |
| `source_id` | TEXT | NOT NULL | Who asserts the link |
| `source_record_id` | TEXT | nullable | Optional pointer into the asserting source |
| `created_at` | TEXT | NOT NULL | When the link was recorded |

Primary key: `link_id`

### place_candidate

A proposed equivalence between two place ids, awaiting a human decision.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `candidate_id` | TEXT | NOT NULL | Content hash over `(left, right, recipe)` |
| `left_place_id` | TEXT | NOT NULL | First place |
| `right_place_id` | TEXT | NOT NULL | Second place |
| `score` | DOUBLE | NOT NULL | 1.0 for an exact identifier match; scored recipes land lower |
| `method` | TEXT | NOT NULL | How the candidate was produced |
| `evidence` | TEXT | NOT NULL | Why these two look like one place. Required |
| `recipe_id` | TEXT | NOT NULL | Which join recipe produced this |
| `decision` | TEXT | NOT NULL | `pending`, `accepted`, or `rejected` |
| `created_at` | TEXT | NOT NULL | When the candidate was proposed |

Primary key: `candidate_id`

### event

Something that happened.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `event_id` | TEXT | NOT NULL | Stable identifier |
| `type` | TEXT | NOT NULL | GEDCOM tag or custom type text, e.g. `BIRT`, `MARR`, `Enslavement Article` |
| `date_start` | TEXT | nullable | ISO-ish start (`YYYY`, `YYYY-MM`, `YYYY-MM-DD`), or the raw text when `date_precision` is `unparsed` |
| `date_end` | TEXT | nullable | ISO-ish end of a range; NULL for a single date or an open end |
| `date_precision` | TEXT | nullable | `day`, `month`, `year`, `range`, `about`, `calculated`, `estimated`, `before`, `after`, or `unparsed` |
| `place_id` | TEXT | nullable | Where the event happened |

Primary key: `event_id`

### participation

A person's role in an event.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `event_id` | TEXT | NOT NULL | The event |
| `person_id` | TEXT | NOT NULL | The person |
| `role` | TEXT | NOT NULL | GEDCOM role, e.g. `principal`, `witness`, `officiant` |

Primary key: `(event_id, person_id, role)`

### relationship

The working graph edge, derived from assertions.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `subject_id` | TEXT | NOT NULL | The subject |
| `predicate` | TEXT | NOT NULL | The relationship type |
| `object_id` | TEXT | NOT NULL | The object |
| `valid_from` | TEXT | NOT NULL | Start of the window; `""` means unknown or unbounded |
| `valid_to` | TEXT | NOT NULL | End of the window; `""` means unknown or unbounded |
| `source_id` | TEXT | NOT NULL | Which source asserted this relationship |

Primary key: `(subject_id, predicate, object_id, valid_from, valid_to, source_id)`

GEDCOM ingest writes one edge per `FAM` link, each with an assertion of the same predicate whose
`source_record_id` is the `FAM` block: `spouse` (both directions, `HUSB` and `WIFE`) and `father` /
`mother` (subject the `CHIL`, object the `HUSB` / `WIFE`). `PEDI` and `ADOP` qualifiers are not carried yet.
Level-0 records that yield no rows are counted by tag in `IngestResult.skipped_records`, and
`genealogy ingest` prints them.

### assertion

An evidence-backed claim. The unit the report cites.

| Column | Type | Nullable | Description |
|--------|------|----------|-------------|
| `assertion_id` | TEXT | NOT NULL | Content hash over `(subject, predicate, object, source)` as first written |
| `subject_id` | TEXT | NOT NULL | The subject of the claim |
| `predicate` | TEXT | NOT NULL | The claim type |
| `object_id` | TEXT | NOT NULL | The object of the claim |
| `source_id` | TEXT | NOT NULL | Which source made the claim |
| `source_record_id` | TEXT | nullable | Pointer into the source: GEDCOM record id, page number, API id |
| `confidence` | TEXT | NOT NULL | `asserted`, `inferred`, or `conflicting` |
| `method` | TEXT | NOT NULL | How the claim was produced, e.g. `gedcom_import` |
| `created_at` | TEXT | NOT NULL | When the claim was recorded |

Primary key: `assertion_id`

## Full DDL

Run `uv run genealogy schema` to see the current DDL. The output is the verbatim SQL that `genealogy init` executes.
