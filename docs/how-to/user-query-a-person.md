# How to query a person and read its provenance

Read every claim about a person and trace each one back to the source record that asserted it.

## Prerequisites

- A database with at least one person ingested (see the [tutorial](../tutorials/getting-started.md))

## List all people

```bash
uv run genealogy persons --database <path>
```

Output shows each person's ID, canonical name, sex, and birth date:

```
6b2d288711e6ac23  William Pitt /Waugh/  (male 28 April 1775)
4b10ec0f3d7825af  William Pitt /Waugh/ Jr  (male 1844)
```

## Read one person's claims

```bash
uv run genealogy person <person_id> --database <path>
```

Example:

```bash
uv run genealogy person 6b2d288711e6ac23 --database tutorial.duckdb
```

Output:

```
William Pitt /Waugh/ (male, born 28 April 1775, died 14 Aug 1852)
person_id 6b2d288711e6ac23

Claims
  event        Death - 14 Aug 1852 - Wilkes County, North Carolina, USA
      source waugh-ged @I1@ INDI (asserted, gedcom_import)
  event        Birth - 28 April 1775 - Adams County, Pennsylvania, USA
      source waugh-ged @I1@ INDI (asserted, gedcom_import)
  name         William Pitt /Waugh/
      source waugh-ged @I1@ INDI (asserted, gedcom_import)

3 claims from 1 source(s)
```

## Reading the provenance

Each claim line shows:

- **Claim type**: `event`, `name`, `relationship`, or `identifier`
- **Content**: what the claim says (event type and date, name spelling, relationship predicate, identifier value)
- **Source**: the source ID (`waugh-ged`) and record pointer (`@I1@ INDI`)
- **Confidence**: `asserted`, `inferred`, or `conflicting`
- **Method**: how the claim was produced (`gedcom_import`, `chronicling_america_name_match`, etc.)

The source and record pointer let you verify the claim against the original record. The confidence tells you how strongly the system believes the claim. The method tells you which adapter or pipeline step produced it.

## What you see

The `person` command prints every assertion about the person: events they participated in, names recorded for them, relationships they hold, and external identifiers attached to them. Each line is one claim, and each claim carries its provenance.

Persons and events are derived: they carry no `source_id` themselves. Provenance lives on the assertion table, which is what this command reads.
