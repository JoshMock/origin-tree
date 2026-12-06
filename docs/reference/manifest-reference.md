# Source manifest reference

Each source in the catalog is described by a YAML manifest in `sources/`. The manifest declares where the data lives, how to access it, what licence applies, and how the source's fields map to canonical tables.

## File location

Manifests live in `sources/<country>/<kind>/<name>.yaml`. For example:

- `sources/chronicling-america.yaml`
- `sources/wikidata.yaml`
- `sources/us/censuses/us-federal-census.yaml`
- `sources/uk/newspapers/british-newspaper-archive.yaml`

## Required fields

Every manifest must declare:

| Field | Type | Description |
|-------|------|-------------|
| `id` | string | Unique identifier for the source (e.g., `chronicling_america`) |
| `title` | string | Human-readable name |
| `kind` | string | Always `source` |
| `provider` | string | Who provides the data |
| `acquisition.method` | string | How to get the data: `api`, `bulk_download`, etc. |
| `acquisition.urls` | list | List of URL entries, each with `url` and `type` |
| `licence` | mapping | Licence information |

## acquisition.urls

Each entry in `acquisition.urls` is a mapping with two keys:

| Key | Type | Description |
|-----|------|-------------|
| `url` | string | The URL (must be http or https) |
| `type` | string | One of: `api`, `query_endpoint`, `download`, `landing_page` |

The `type` field is closed on purpose. A consumer branches on the value:

- `api`: answers a program with structured records
- `query_endpoint`: answers only when asked a question; a bare request is refused
- `download`: serves files for bulk retrieval
- `landing_page`: a page written for a person

A manifest may declare at most one queryable URL (`api` or `query_endpoint`), because an adapter queries one endpoint.

An empty list (`urls: []`) is legal only with an `acquisition.note` explaining why nothing is checkable.

## acquisition block

| Field | Type | Description |
|-------|------|-------------|
| `method` | string | `api`, `bulk_download`, etc. |
| `urls` | list | URL entries (see above) |
| `params` | mapping | Query parameters (optional) |
| `auth` | string | `none`, `api_key`, `oauth`, etc. |
| `size_estimate` | string | Human-readable size description |
| `refresh` | string | How often the data updates: `continuous`, `annual`, `one-off`, etc. |
| `timeout_seconds` | integer | Request timeout (optional) |
| `retries` | integer | Number of retries on failure (optional) |
| `row_cap` | integer | Maximum rows per query (optional) |
| `date_window_years` | integer | Date window for searches (optional) |
| `note` | string | Explanation when `urls: []` or other special case |

## licence block

| Field | Type | Description |
|-------|------|-------------|
| `status` | string | `open`, `restricted`, or `needs-check` |
| `url` | string | URL to the licence text |
| `id` | string | Licence identifier (e.g., `cc0-1.0`) (optional) |
| `note` | string | Human-readable explanation of the terms |

## coverage block

| Field | Type | Description |
|-------|------|-------------|
| `dates` | string | Date range covered (e.g., `1756-1963`, `all`) |
| `places` | string | Geographic coverage (e.g., `United States`, `worldwide`) |
| `entities` | list | What kind of entities: `person`, `place`, `newspaper_page`, etc. |

## schema block

The `schema` block maps the source's fields to canonical tables. It varies by source but typically includes:

| Field | Type | Description |
|-------|------|-------------|
| `entity` | list | Field definitions: `{name, type}` |
| `claims` | mapping | How source properties map to canonical predicates |
| `mention_predicate` | string | The predicate the adapter emits for a mention |
| `confidence` | string | Confidence level: `asserted`, `inferred`, `conflicting` |
| `method` | string | Method name for assertions |
| `tiers` | list | An ordered fallback ladder: `{name, method, confidence}` per tier, strictest first. The adapter stops at the first rung that yields exactly one candidate and writes that rung's `method` and `confidence` on the assertion, so a fallback match never looks like an exact one. A rung that would drop a part of the place string that resolved is not run at all. `name` is a matching strategy the adapter implements. Declaring no `tiers` keeps the single exact-match behaviour |
| `mentions_heading` | string | Heading the report uses for mentions |
| `post_filter` | mapping | Post-processing filter rules |
| `identifier_scheme` | string | Scheme for external identifiers |

## search block

Sources with a `search:` block work through the generic search engine. The block declares:

| Field | Type | Description |
|-------|------|-------------|
| `url` | string | Search endpoint URL |
| `params` | mapping | Query parameters with placeholders (`{name}`, `{row_cap}`, etc.) |
| `auth` | mapping | Authentication type |
| `response_format` | string | `json` (default) or `sru`. An `sru` block points `url` at a Search/Retrieve endpoint and the engine parses the XML envelope into the same `{results_path, total_path}` shape |
| `results_path` | string | JSON path to the results array |
| `total_path` | string | JSON path to the total count (optional) |
| `row_cap` | integer | Maximum results per query |
| `timeout_seconds` | integer | Request timeout |
| `retries` | integer | Number of retries |
| `record_kind` | string | Kind of record this produces |
| `fields` | mapping | How to extract fields from results |
| `post_filter` | mapping | Post-processing filter rules |
| `url_template` | string | Template for building record URLs |

Placeholders in `params`: `{name}`, `{row_cap}`, `{year_start}`, `{year_end}`. The engine refuses a placeholder it cannot fill.

## joins block

| Field | Type | Description |
|-------|------|-------------|
| `target` | string | What this source joins to (e.g., `gedcom`) |
| `via` | string | How the join is made |

## provenance block

| Field | Type | Description |
|-------|------|-------------|
| `required` | boolean | Whether provenance is required |
| `record_pointer` | string | What the assertion's `source_record_id` points to |

## Example: Chronicling America

```yaml
id: chronicling_america
title: Chronicling America
kind: source
provider: Library of Congress
acquisition:
  method: api
  urls:
    - url: https://www.loc.gov/collections/chronicling-america/
      type: api
  params:
    fo: json
    sort: date
  auth: none
  size_estimate: a few KB per search, ~1 KB per word-coordinates fetch
  refresh: continuous
  row_cap: 160
  date_window_years: 2
  timeout_seconds: 60
  retries: 1
coverage:
  dates: 1756-1963
  places: United States
  entities: [newspaper_page]
licence:
  status: open
  url: https://www.loc.gov/collections/chronicling-america/
  note: >-
    Pre-1929 pages are public domain. For later items the Library of Congress
    places the final rights assessment on the user.
schema:
  entity:
    - {name: resource_id, type: string}
    - {name: page_url, type: string}
    - {name: title, type: string}
    - {name: publication_date, type: date}
    - {name: snippet, type: string}
    - {name: image_url, type: string}
  mention_predicate: mentioned_in
  confidence: inferred
  method: chronicling_america_name_match
  mentions_heading: Newspaper mentions
  post_filter:
    source_field: word_coordinates_url
    snippet_field: relevant_snippet
    tag_open: "[[tag]]"
    tag_close: "[[/tag]]"
joins:
  - target: gedcom
    via: >-
      name match against OCR. Never automatic identity: a mention is a page
      fact, not a link.
provenance:
  required: true
  record_pointer: the LOC page URL, carried as the assertion's source_record_id
```

## Adding a new source

Create a YAML file in `sources/<country>/<kind>/` following the structure above. The quality gate checks validate that:

- Every required field is present
- `licence.status` is one of `open`, `restricted`, `needs-check`
- Each URL entry has `url` and `type`
- `type` is one of `api`, `query_endpoint`, `download`, `landing_page`
- At most one queryable URL is declared
- `id` is unique across all manifests
