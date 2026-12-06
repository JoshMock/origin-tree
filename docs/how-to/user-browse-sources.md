# How to browse the source catalog in a web UI

The catalog is one YAML manifest per source. When you want to see what is there before
writing an adapter, `genealogy browse` serves the manifests as a small site on localhost.

## Run it

```bash
uv run genealogy browse
```

It reads `sources/` once at startup and prints the address it bound, for example:

```
serving <count> source(s) on http://127.0.0.1:8765/
```

Open that address. Use `--host 0.0.0.0` to reach it from another machine on the same
network, or `--port` to move it.

## What the pages show

- **Sources** (`/`) lists every manifest grouped by country of filing, with its provider,
  ingest state, licence and acquisition method. The filter box narrows the list by title,
  provider, place or id.
- **A source page** (`/source/<id>`) gathers one manifest: coverage, dates, entities, the
  URLs it declares, the columns its `schema.entity` block describes, how it joins, its
  licence note, and the full manifest. When the source has a `search:` block with a URL, the
  page has a form that fetches a small live sample from the source's own endpoint.
- **Map** (`/map`) places a marker at every country or US state named in a source's
  `coverage.places`. A source that says it covers the world is listed separately rather than
  pinned to one country, and one whose coverage names no country the map knows is listed as
  "not on the map" so it is never given a pin it did not claim. The marker is a country
  centre, not a record location.
- **Needs work** (`/problems`) lists the sources that need a person: a licence to read, an
  endpoint or adapter that is missing, a manifest that will not parse, or a URL the nightly
  probe could not reach. Each entry names the suggested fix and has a button that opens a
  new issue on the repository with the detail filled in.

## Previews and the network

Only a preview request contacts the network. Every other page is rendered from the
manifests, so the browser works offline. Pass `--offline` to refuse previews as well and
serve the catalog pages only. A preview writes nothing to the database or the repo.

Preview works for the sources the generic search engine can query, the ones with a
`search:` block that declares a `url`. A source read through a form (FreeBMD) or served
only by a purpose-built adapter has no generic sample, and its page says so.

## Issue buttons

The "Open issue" buttons need the repository URL. It is read from `[project.urls]` in
`pyproject.toml`; when it is absent the buttons are replaced by a note, and nothing is
guessed.

## Why not Datasette

The issue suggested Datasette. Datasette browses SQLite databases, and this repo's catalog
is YAML manifests with a DuckDB store, so pointing Datasette at it would need an export step
and a second copy of the data. The browser is plain standard-library HTTP over the
manifests; it adds no dependency and can never drift from the files it shows.
