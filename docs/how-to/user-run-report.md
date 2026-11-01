# How to run a report

Render one person's claims as an evidence-linked timeline in Markdown or HTML.

## Prerequisites

- A database with at least one person

## Render Markdown

```bash
uv run genealogy report <person_id> --database <path>
```

Example:

```bash
uv run genealogy report 6b2d288711e6ac23 --database tutorial.duckdb
```

Output:

```markdown
# William Pitt /Waugh/

person_id `6b2d288711e6ac23`

male · born 28 April 1775 · died 14 Aug 1852

## Timeline

- **28 April 1775** - Birth - Adams County, Pennsylvania, USA
  - Source: `waugh-ged` `@I1@ INDI` (asserted, gedcom_import)
- **21 Mar 1820** - Enslavement Article for Runaway/Fugitive - Alexandria, Virginia, USA
  - Source: `waugh-ged` `@I1@ INDI` (asserted, gedcom_import)
- **14 Aug 1852** - Death - Wilkes County, North Carolina, USA
  - Source: `waugh-ged` `@I1@ INDI` (asserted, gedcom_import)
- **undated** - Burial - Wilkesboro, Wilkes, North Carolina, USA
  - Source: `waugh-ged` `@I1@ INDI` (asserted, gedcom_import)

## Claims

- **name** - William Pitt /Waugh/
  - Source: `waugh-ged` `@I1@ INDI` (asserted, gedcom_import)
```

## Render HTML

```bash
uv run genealogy report <person_id> --format html --database <path>
```

## Write to a file

```bash
uv run genealogy report <person_id> --database <path> --out report.md
uv run genealogy report <person_id> --format html --database <path> --out report.html
```

## What the report shows

The report renders one person's claims as an evidence-linked timeline. Every line carries the source and record pointer its assertion names. Events sort by parsed date. An unparseable date sorts last rather than pretending to be the earliest event.

The Timeline section shows events in chronological order. The Claims section shows names, relationships, and identifiers. Each entry shows the source ID, the record pointer, the confidence, and the method.

## Flags

- `--format`: `markdown` (default) or `html`
- `--out`: write to this file instead of stdout
- `--database`: path to the DuckDB database
