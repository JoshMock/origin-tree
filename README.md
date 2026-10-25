# Origin Tree

A genealogy data layer that keeps provenance on every assertion. Take a GEDCOM (or a
society's spreadsheet export), land it in canonical tables where every fact carries the record
it came from, join it against open sources, and emit a report you can check line by line.

This repository contains **recipes, not datasets**. Source files stay where their licences
live and are fetched at build time.

## The promise

Bring your data in and take it out whenever you like: every table and every citation, in open
formats, runnable on your own machine. The public knowledge never goes behind a paywall.

## Status

Walking skeleton. `ort init` creates a local DuckDB database; the canonical schema, GEDCOM
ingestion, and the person query land in tasks 1.2–1.5. Nothing here is useful yet.

## Build

Requires a stable Rust toolchain (1.85+) and a C++ toolchain for the bundled DuckDB build.

```sh
cargo build --release
./target/release/ort --help
./target/release/ort init --database ort.duckdb
```

The first build compiles DuckDB and takes several minutes.

## Licence

Code is Apache-2.0 (see [LICENSE](LICENSE)). The catalog and any data this project publishes
are CC0 1.0. Demo datasets keep their own licences and are never vendored here.

## The name

An origin tree is the graph of every line of descent from a common ancestor — the shape this
data layer is built to hold. The CLI is `ort`, the domain is `origin-tree.dev`.
