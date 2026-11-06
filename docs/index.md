# Origin Tree documentation

Origin Tree is a genealogy data layer that keeps provenance on every assertion. Ingest a GEDCOM or a society's spreadsheet export into canonical DuckDB tables where every fact carries the record it came from, join it against open sources, and emit a report you can check line by line. Every derived claim traces back to its source record.

## Catalog status

Source descriptors live in `sources/`, one manifest per source. Their counts are deliberately not
restated here: the hub's published index is the authoritative record of how many sources exist, how
their licences split, and how many have nothing checkable. A number typed into prose goes stale the
moment a manifest lands, so this page states none.

This documentation has two tracks. The **user track** covers using the `genealogy` CLI: ingesting data, querying people and places, running reports, and working with candidates and decisions. The **contributor track** covers extending the codebase: adding source adapters, writing join recipes, and maintaining the catalog.

## User track

| Document | What it covers |
|----------|----------------|
| [Tutorial: from checkout to cited person](tutorials/getting-started.md) | End-to-end walkthrough using the bundled demo data |
| [How-to: query a person and read its provenance](how-to/user-query-a-person.md) | Read every claim about a person and trace each to its source |
| [How-to: ingest a GEDCOM](how-to/user-ingest-gedcom.md) | Load a GEDCOM file into the canonical tables |
| [How-to: attach an external identifier](how-to/user-attach-identifier.md) | Link a person to a Wikidata, FamilySearch, LOC, or VIAF identifier |
| [How-to: propose and decide a person match](how-to/user-propose-person-match.md) | Run identity resolution and accept or reject candidates |
| [How-to: propose and decide a place match](how-to/user-propose-place-match.md) | Run place resolution and accept or reject candidates |
| [How-to: run a report](how-to/user-run-report.md) | Render an evidence-linked timeline in Markdown or HTML |
| [How-to: publish a derived dataset](how-to/user-publish-a-dataset.md) | Export a Data Package and index it so others can pin a version |
| [How-to: add a source from the catalog](how-to/user-add-source.md) | Use a catalogued source in your workflow |
| [Reference: CLI commands](reference/cli-reference.md) | Every subcommand and flag, generated from `--help` |
| [Reference: canonical schema](reference/schema-reference.md) | Tables, columns, and primary keys |
| [Reference: source manifests](reference/manifest-reference.md) | Fields and structure of `sources/*.yaml` |
| [Reference: join recipes](reference/recipe-reference.md) | Format of `joins/identity/*.yaml` and `joins/place/*.yaml` |
| [Reference: environment and configuration](reference/environment-reference.md) | `pyproject.toml`, `Makefile`, and runtime requirements |

## Contributor track

| Document | What it covers |
|----------|----------------|
| [Explanation: the provenance spine](explanation/provenance-spine.md) | How every claim traces to its source |
| [Explanation: identity resolution](explanation/identity-resolution.md) | How person matching works |
| [Explanation: adapters and manifests](explanation/adapters-and-manifests.md) | How source adapters read manifests |
| [Explanation: guardrails](explanation/guardrails.md) | The mechanical checks that enforce invariants |
| [How-to: add a canonical model](how-to/contributor-add-canonical-model.md) | Add a new table to the schema |
| [How-to: add a join recipe](how-to/contributor-add-join-recipe.md) | Write a new identity or place recipe |
| [How-to: add a source adapter](how-to/contributor-add-source-adapter.md) | Write an adapter for a new source |
| [How-to: debug a provenance gap](how-to/contributor-debug-provenance-gap.md) | Find and fix missing provenance |
| [How-to: review a change](how-to/contributor-review-protocol.md) | The review protocol before pushing |
| [How-to: run agents with Bernstein](how-to/contributor-run-agents-with-bernstein.md) | Orchestrate CLI coding agents with `bernstein.yaml`, gated by the repo's checks |
| [How-to: run the guardrails](how-to/contributor-run-guardrails.md) | Run the mechanical checks |
| [Contributing guide](CONTRIBUTING.md) | Overview for contributors |
