# Add a new source adapter end to end

A source adapter reads a catalogued source and writes rows into the canonical tables.
The manifest declares where the data lives and how a claim maps into the tables; the
adapter module does the work. Nothing about the source's endpoint, parameter names,
response path, or field names lives in Python.

## Before you start

Read the source's terms of use. A manifest's `licence`, `licence.note`, `auth` and
`acquisition.note` record what the provider documents, never what a request happened
to get away with. An endpoint that answered a keyless query is not evidence that
access is granted. Where the terms and the observed behaviour disagree, the terms
govern.

## 1. Write the manifest

Create a YAML file under `sources/` in the appropriate subdirectory (grouped by
country and kind: `sources/us/newspapers/`, `sources/uk/censuses/`, etc.). The
manifest must declare at minimum:

```yaml
id: my-source-id
title: My Source
kind: source
provider: Provider Name
acquisition:
  method: api  # or bulk_download, scrape, manual
  urls:
    - url: https://example.org/api
      type: api  # or query_endpoint, download, landing_page
  auth: none  # or api_key with env_var and header/param
licence:
  status: open  # or restricted, needs-check
```

If the source is searchable through the generic engine, add a `search:` block:

```yaml
search:
  url: https://example.org/search
  params:
    q: "{name}"
    limit: "{row_cap}"
  results_path: results
  record_kind: archival_description
  fields:
    record_key: id
    title: name
    url: link
  auth:
    type: none
```

The `search:` block must declare `url`, `params`, `results_path`, `record_kind`, and
`fields` with `record_key`, `title`, and a link (`fields.url` or `url_template`). A
missing key is a `KeyError` after the network request; an unfilled placeholder is
sent literally and the API answers zero results. `check_search_blocks_declare_contract`
(`scripts/checks.py:617-687`) enforces this at commit time.

## 2. Write the adapter module

Create `src/genealogy/my_source.py`. The module reads the manifest and writes rows
into the canonical tables via the `IngestResult` dataclass
(`src/genealogy/ingest.py:70-102`). The adapter returns an `IngestResult`; the CLI
calls `insert()` to write the rows.

The adapter must not hardcode a URL. The guardrail `check_no_hardcoded_endpoints`
(`scripts/checks.py:165-192`) refuses any line in `src/genealogy/*.py` that contains
`http://` or `https://` outside a comment. Read the URL from the manifest via
`query_url()` (`src/genealogy/manifest.py:121-142`).

The adapter must not print. Library modules return values; only `cli.py` prints.
`check_print_discipline` (`scripts/checks.py:324-339`) enforces this.

If the adapter asserts a mention (a claim about a record it actually read), set
`schema.mention_predicate: mentioned_in` in the manifest. If the adapter matches a
name in the source's index without reading the record, set
`schema.mention_predicate: name_lead`. A generic search hit is a name lead, not a
citation; the claim it writes is the weak one, rendered in its own report section.
`check_mention_predicates_render` (`scripts/checks.py:947-1000`) enforces that the
predicate is one the report can label.

## 3. Write the tests

Create `tests/test_my_source.py`. The test file must assert something: at least one
`assert`, `pytest.raises`, `pytest.fail`, or `pytest.warns`. A test that asserts
nothing passes forever and protects nothing. `check_tests_assert_something`
(`scripts/checks.py:378-399`) enforces this.

Test the adapter against a fixture, not the network. Mock the HTTP layer or use a
recorded response. The demo idempotency check rebuilds the database twice and
compares row counts; your adapter must be idempotent too. `record_id` is hashed over
`(source_id, record_key)` and the assertion is keyed on its own content hash, so a
re-run is a no-op (`ON CONFLICT DO NOTHING`).

## 4. Update the README

Add the new subcommand to README.md and docs/ if the adapter introduces one.
`check_readme_matches_cli` enforces that at commit time. Do not add the source to a
catalog count sentence: counts are deliberately absent from the docs, and the hub's
registry index is the authoritative record.

## 5. Run the guardrails

```bash
uv run python scripts/checks.py
```

The fast checks run in seconds. If they pass, commit. The pre-push hook runs the
full suite (ruff, pytest, the dependency audit, the demo idempotency check). Fix
what fails; do not reach for `--no-verify`.

## 6. Run the review protocol

Hand the diff to an agent that did not write it. The reviewer applies fixes as it
goes and does not commit. The protocol is in AGENTS.md under "Review before you
push". Attest the review in the commit message:

```
Reviewed-by: <reviewer> (<how it was reviewed>)
```

The `commit-msg` hook refuses a code change without it.
