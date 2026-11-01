# How to ingest a GEDCOM

Load a GEDCOM file into the canonical tables as one assertion per fact.

## Prerequisites

- A GEDCOM file (`.ged`)
- A database initialised with the canonical schema (see the [tutorial](../tutorials/getting-started.md))

## Run the ingest

```bash
uv run genealogy ingest --gedcom <path> --source-id <id> --database <path>
```

Example:

```bash
uv run genealogy ingest --gedcom .cache/demo/waugh.ged --source-id waugh-ged --database tutorial.duckdb
```

Output:

```
ingested waugh.ged as waugh-ged: 8 people, 8 names, 8 places, 18 events, 18 participations, 26 assertions
```

## Required flags

- `--gedcom`: path to the GEDCOM file
- `--source-id`: the catalog ID for this file (e.g., `waugh-ged`). This becomes the `source_id` on every assertion the ingest writes.
- `--database`: path to the DuckDB database

## What happens

The ingest reads the GEDCOM and writes:

- One `person` row per individual
- One `person_name` row per name spelling, carrying the source ID
- One `place` row per unique place string
- One `event` row per BIRT, DEAT, MARR, BURI, or custom event
- One `participation` row linking each person to each event they participated in
- One `assertion` row per fact, carrying the source ID and the GEDCOM record pointer (e.g., `@I1@ INDI`)

## Idempotency

The canonical tables carry primary keys, and inserts use `ON CONFLICT DO NOTHING`. Re-running the ingest on the same file does not duplicate rows. The row counts and person IDs stay the same.

## Source ID choice

The `--source-id` should match an entry in `sources/` when one exists. For a GEDCOM that is not in the catalog, pick a stable identifier you will recognise later (e.g., `my-family-ged`). The source ID is what ties every assertion back to this ingest.

## Next steps

- [Query a person and read its provenance](user-query-a-person.md)
- [Run a report](user-run-report.md)
