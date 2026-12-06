# Origin Tree

> **Working name.** "Origin Tree" is provisional, not the final product name. The CLI is
> `genealogy`. No domains are bought and no trademark clearance has been run while the name is
> provisional.

A genealogy data layer that keeps provenance on every assertion. Take a GEDCOM or a society's
spreadsheet export, land it in canonical tables where every fact carries the record it came from,
join it against open sources, and emit a report you can check line by line. Every derived claim
traces back to its source record, and a candidate equivalence is never a merge until a person
decides it.

This repository contains **recipes, not datasets**. Source files stay where their licences live
and are fetched at build time — which is also why the GPL-3.0 demo GEDCOM is not vendored here.
Bring your data in and take it out whenever you like: every table and every citation, in open
formats, runnable on your own machine.

## Status

The catalog is described by the manifests in `sources/`, and the published index at the hub is the
authoritative count. Numbers are deliberately not restated here: they change with every weekly
discovery run, and a typed count goes stale the moment a manifest lands.

Walking skeleton: the canonical tables are authored as Pydantic models and emitted as SQL DDL;
`genealogy init` creates a local DuckDB database and applies them; `genealogy ingest` loads a GEDCOM
into those tables as one assertion per fact; `genealogy person <id>` prints every claim about a
person with the source record it came from. See the [tutorial](docs/tutorials/getting-started.md)
for the whole path end to end.

## Quickstart

```sh
mise run demo          # fetch the demo GEDCOM, run the pipeline, render the report (offline)
mise run demo-online   # same, plus newspaper mentions and the Wikidata beat (needs network)
mise run check         # run the test suite plus every quality gate
```

Every pull request runs one CI job per quality gate (`mise run check:<name>`) in
[`.github/workflows/checks.yml`](.github/workflows/checks.yml).

`mise run demo` is the whole thing as one command: it fetches the Waugh family GEDCOM (GPL-3.0, from
the tidygedcom R package, pinned by URL and sha256), initialises a DuckDB database with the
canonical schema, ingests the GEDCOM as one assertion per fact, and renders an evidence-linked
timeline in both Markdown and HTML into `demo/report.md` and `demo/report.html`. No cloud account,
no API key, no network beyond the one fetch. The outputs are committed to the repo so you can read
them without running anything; see [`demo/README.md`](demo/README.md) for what they show and what
they deliberately do not.

## Setup

Requires Python 3.11+, [uv](https://docs.astral.sh/uv/), and
[mise](https://mise.jdx.dev/) for the demo and quality-gate tasks.

```sh
uv sync
uv run genealogy --help
uv run genealogy init --database genealogy.duckdb
uv run genealogy ingest --gedcom path/to/file.ged --source-id my-gedcom
uv run genealogy persons                          # list ids
uv run genealogy person <id>                      # every claim, with its source
uv run genealogy report <id>                      # evidence-linked timeline (Markdown)
```

## Documentation

Start at [`docs/index.md`](docs/index.md), which splits the documentation into a user track and a
contributor track. The same pages are published at <https://joshmock.github.io/origin-tree/>
(built with `mise run docs`, deployed by `.github/workflows/docs.yml`).

| Track | Start here |
|-------|-----------|
| Using the `genealogy` CLI | [Tutorial: from checkout to cited person](docs/tutorials/getting-started.md) |
| Browsing every catalogued source | [How-to: browse the source catalog](docs/how-to/user-browse-sources.md) |
| Every command and flag | [CLI reference](docs/reference/cli-reference.md) |
| Canonical tables and columns | [Schema reference](docs/reference/schema-reference.md) |
| Changing the codebase | [Contributing guide](docs/CONTRIBUTING.md) |
| Why the design works this way | [Explanation: the provenance spine](docs/explanation/provenance-spine.md) |

`AGENTS.md` is the contract for anyone changing this repo: the invariants, the rules no check can
enforce, and the review step before pushing. A fresh clone must enable the hooks once:

```bash
git config core.hooksPath .githooks
```

## Layout

```text
src/genealogy/        the Python package (models, schema, adapters, matching, CLI)
docs/                 user-facing and contributor-facing documentation
tests/                one file per module, plus the schema drift guard and golden path
sources/              one YAML per source dataset, grouped <country>/<kind>/
schemas/              per-source field mappings
transforms/           normalisation logic
joins/                join recipes and identifier bridges
pipelines/            end-to-end pipelines
examples/             worked examples on public data
reviews/              extracted claims awaiting a person's accept/reject
scripts/              quality gates and dev tooling (not part of the package)
```

The full layout, including generated and gitignored directories, is in the
[environment reference](docs/reference/environment-reference.md).

## Licence

Code is Apache-2.0 (see [LICENSE](LICENSE)). The catalog and any data this project publishes are
CC0 1.0. Demo datasets keep their own licences and are never vendored here.

## Why "Origin Tree"

An origin tree is the graph of every line of descent from a common ancestor — the shape this data
layer is built to hold. The name is provisional while the product is still finding its shape.
