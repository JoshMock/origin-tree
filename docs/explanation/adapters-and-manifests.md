# Adapters and manifests

Source endpoints and property maps live in `sources/*.yaml`, never in code. Adding a
source is a data change (a new YAML file), not a code change. The guardrail
`check_no_hardcoded_endpoints` (`scripts/checks.py:165-180`) enforces this by
scanning every `.py` file under `src/genealogy/` and refusing any line that contains
`http://` or `https://` outside a comment. A URL in a module is where the manifest
layer quietly stops being true.

## What a manifest declares

Every manifest under `sources/` is a mapping that declares at minimum:

- `id` — unique across the catalog (case-insensitive). The CLI and the nightly probe
  address sources by this id.
- `title`, `kind`, `provider` — human-readable metadata.
- `acquisition.method` — how the data is reached (`api`, `bulk_download`, `scrape`,
  `manual`).
- `acquisition.urls` — a list of `{url, type}` entries. Each entry says what it is:
  `api` (answers a program with structured records), `query_endpoint` (answers only
  when asked a question), `download` (serves files for bulk retrieval), or
  `landing_page` (a page written for a person). The set is closed
  (`src/genealogy/manifest.py:54`); a free-text field would collect "search page",
  "API", and "endpoint" for the same thing, and a consumer cannot branch on prose.
- `licence.status` — one of `open`, `restricted`, `needs-check`. The catalog records
  why a source is unusable rather than pretending it does not exist.

A manifest with `urls: []` is legal, but only with an `acquisition.note` explaining
why nothing is checkable. An empty list without a note reads as an unfinished entry,
not a stated fact (`scripts/checks.py:497-502`).

A manifest declares at most one queryable URL (`api` or `query_endpoint`). With two,
`query_url()` would return whichever comes first in the list, and that is how the
OHM manifest's second `api` URL slipped past review once already
(`src/genealogy/manifest.py:105-118`).

## The generic search engine

`src/genealogy/search.py` is a single engine that serves several catalogued search
sources. Nothing about a particular source (endpoint, parameter names, response path,
field names, envelope) lives in Python. The manifest's `search:` block declares:

- `url` — the request URL.
- `params` — how query parameters are built from a name (and optional date window).
  Placeholders are `{name}`, `{row_cap}`, `{year_start}`, `{year_end}`; anything else
  is refused at commit time because an unfilled placeholder is sent literally and the
  API answers zero results, which reads as "no mentions"
  (`scripts/checks.py:745-804`).
- `response_format` — `json` by default. Set it to `sru` when the endpoint answers
  XML instead of JSON: the engine parses the SRU `searchRetrieveResponse` envelope
  and hands the manifest the same `results_path` / `total_path` shape, so an XML
  source stays a data change rather than a module. Delpher is the first one.
- `results_path` — the dotted path to the results list inside the response.
- `record_kind` — what the artifact is (`newspaper_page`, `book`,
  `archival_description`, ...).
- `fields` — the source's own record key (`record_key`), a title, and a link
  (`fields.url` or `url_template`). A citation the reader cannot click is not a
  citation.
- `auth` — `none` for keyless endpoints, or `api_key` with `env_var` naming the
  environment variable and `header` or `param` naming how the key is sent. A missing
  key refuses before making any request.

Two rules are enforced rather than documented, because both failure modes are silent:

- A `{placeholder}` left unsubstituted in `search.params` raises. Asking a real API
  for `rows={row_cap}` returns a well-formed envelope with zero results, which reads
  exactly like "this person is not in the collection".
- When the manifest declares `total_path`, a response that reports matches while
  returning none raises. The envelope is the thing most likely to be wrong when a new
  source is added, and a wrong envelope must not look like an empty result.

The post-filter rejects any result whose searchable text does not contain the
searched name. The search index produces false positives; without the filter the hit
list fills with noise.

## Why endpoints stay out of code

The manifest layer exists because adding a source should be a YAML file, not a code
change. A URL in a module is where that quietly stops being true. The guardrail
catches it mechanically, but the reason is not the check: the reason is that a source
descriptor in code is a source descriptor that drifts from the catalog, and a catalog
that does not reflect what the code does is a catalog that lies.

The same principle applies to property maps. A Wikidata property-to-canonical-predicate
mapping lives in `sources/wikidata.yaml` under `schema.claims`, not in
`src/genealogy/wikidata.py`. A Chronicling America field mapping lives in
`sources/chronicling-america.yaml` under `schema.entity`, not in
`src/genealogy/chronicling.py`. The adapter reads the manifest and does the work;
nothing about the source's shape lives in Python.
