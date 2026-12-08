# Tutorial: from checkout to cited person

This tutorial walks you through the full workflow using the bundled demo data. You will clone the repo, install dependencies, initialise a database, ingest a GEDCOM, query a person, and render a report. Every command is real and was verified against the repository.

## Prerequisites

- Python 3.11 or later
- [uv](https://docs.astral.sh/uv/) package manager
- Git

## Step 1: clone the repository

```bash
git clone <repository-url>
cd origin-tree
```

## Step 2: install dependencies

```bash
uv sync
```

This creates a virtual environment and installs the `genealogy` package and its dependencies.

## Step 3: fetch the demo data

The repository includes a mise task that fetches the demo GEDCOM and verifies its checksum:

```bash
mise run fetch-demo-data
```

This downloads the Waugh family GEDCOM (GPL-3.0, from the tidygedcom R package) into `.cache/demo/waugh.ged`.

## Step 4: initialise a database

Create a fresh DuckDB database with the canonical schema:

```bash
uv run genealogy init --database tutorial.duckdb
```

Output:

```
initialised tutorial.duckdb (DuckDB v2.0.0, 14 canonical tables)
```

## Step 5: ingest the GEDCOM

Load the demo GEDCOM into the database:

```bash
uv run genealogy ingest --gedcom .cache/demo/waugh.ged --source-id waugh-ged --database tutorial.duckdb
```

Output:

```
ingested waugh.ged as waugh-ged: 8 people, 8 names, 8 places, 18 events, 18 participations, 26 assertions
1 date(s) kept raw and flagged unparsed: Aft. Oct 1896
```

Every fact in the GEDCOM becomes one or more assertions, each carrying the source record it came from.

## Step 6: list the people

See every person in the database:

```bash
uv run genealogy persons --database tutorial.duckdb
```

Output (abbreviated):

```
4045c76d8766c222  James Monroe /Waugh/  (male 10 Nov 1867)
e87e6da5e7d8d8a9  John William "Bud" /Waugh/  (male 13 Dec 1879)
2e329eb866a3783f  Laura /Watkins/  (female abt 1846)
a7fc9eed94d6d92b  Martha Law /Segraves/  (female Oct 1814)
b16e3b0bd3a120ec  Matilda /Grinton/  (female abt 1797)
23263ac5821bb487  W. Henderson /Waugh/  (male abt 1835)
6b2d288711e6ac23  William Pitt /Waugh/  (male 28 April 1775)
4b10ec0f3d7825af  William Pitt /Waugh/ Jr  (male 1844)
```

Each line shows the person ID, canonical name, sex, and birth date.

## Step 7: query one person

Read every claim about William Pitt Waugh:

```bash
uv run genealogy person 6b2d288711e6ac23 --database tutorial.duckdb
```

Output:

```
William Pitt /Waugh/ (male, born 28 April 1775, died 14 Aug 1852)
person_id 6b2d288711e6ac23

Claims
  event        Death - 1852-08-14 - Wilkes County, North Carolina, USA
      source waugh-ged @I1@ INDI (asserted, gedcom_import)
  event        Enslavement Article for Runaway/Fugitive - 1820-03-21 - Alexandria, Virginia, USA
      source waugh-ged @I1@ INDI (asserted, gedcom_import)
  event        Birth - 1775-04-28 - Adams County, Pennsylvania, USA
      source waugh-ged @I1@ INDI (asserted, gedcom_import)
  event        Burial - Wilkesboro, Wilkes, North Carolina, USA
      source waugh-ged @I1@ INDI (asserted, gedcom_import)
  name         William Pitt /Waugh/
      source waugh-ged @I1@ INDI (asserted, gedcom_import)

5 claims from 1 source(s)
```

Every claim shows the source ID (`waugh-ged`) and the record pointer (`@I1@ INDI`). This is the provenance the system promises: you can trace every fact back to where it came from.

## Step 8: render a report

Generate an evidence-linked timeline in Markdown:

```bash
uv run genealogy report 6b2d288711e6ac23 --database tutorial.duckdb
```

Output:

```markdown
# William Pitt /Waugh/

person_id `6b2d288711e6ac23`

male · born 28 April 1775 · died 14 Aug 1852

## Timeline

- **1775-04-28** - Birth - Adams County, Pennsylvania, USA
  - Source: `waugh-ged` `@I1@ INDI` (asserted, gedcom_import)
- **1820-03-21** - Enslavement Article for Runaway/Fugitive - Alexandria, Virginia, USA
  - Source: `waugh-ged` `@I1@ INDI` (asserted, gedcom_import)
- **1852-08-14** - Death - Wilkes County, North Carolina, USA
  - Source: `waugh-ged` `@I1@ INDI` (asserted, gedcom_import)
- **undated** - Burial - Wilkesboro, Wilkes, North Carolina, USA
  - Source: `waugh-ged` `@I1@ INDI` (asserted, gedcom_import)

## Claims

- **name** - William Pitt /Waugh/
  - Source: `waugh-ged` `@I1@ INDI` (asserted, gedcom_import)
```

Events sort by parsed date. An unparseable date sorts last rather than pretending to be the earliest event.

To write the report to a file:

```bash
uv run genealogy report 6b2d288711e6ac23 --database tutorial.duckdb --out william-waugh.md
```

To render HTML instead:

```bash
uv run genealogy report 6b2d288711e6ac23 --format html --database tutorial.duckdb --out william-waugh.html
```

## Step 9: list the places

See every place in the database:

```bash
uv run genealogy place --database tutorial.duckdb
```

Output:

```
8 place(s):
  2a92151827613c9d  Adams County, Pennsylvania, USA  (? to ?)  no coordinates
  dc2fac632b188f2b  Alexandria, Virginia, USA  (? to ?)  no coordinates
  1d710c80910624a3  Henderson County, Tennessee, USA  (? to ?)  no coordinates
  97e2239d89d748c7  North Carolina, USA  (? to ?)  no coordinates
  cdaa2ec7e1eba46f  North Wilkesboro, Wilkes, North Carolina, USA  (? to ?)  no coordinates
  260ceeec6dcc7d79  Wilkes County, North Carolina, USA  (? to ?)  no coordinates
  0bc6955f1b229f69  Wilkesboro, Wilkes, North Carolina, USA  (? to ?)  no coordinates
  20320bf3128db4ab  Yuma, Henderson, Tennessee, USA  (? to ?)  no coordinates
```

Each place shows its ID, name, validity window, and whether coordinates are attached.

## What you built

You have a working database with:

- 8 people, each with a stable person ID
- 8 names, each tied to a source record
- 8 places, each with a place ID
- 18 events (births, deaths, burials, and other life events)
- 18 participations (who was involved in each event)
- 26 assertions (the provenance layer connecting every claim to its source)

Every claim traces to `waugh-ged @I1@ INDI` or similar. The system keeps that provenance intact as you add more sources, propose matches, and make decisions.

## Next steps

- [Query a person and read its provenance](../how-to/user-query-a-person.md)
- [Attach an external identifier](../how-to/user-attach-identifier.md)
- [Propose and decide a person match](../how-to/user-propose-person-match.md)
- [Run a report](../how-to/user-run-report.md)
