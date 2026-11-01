# How to attach an external identifier

Link a person to an identifier from an external authority file (Wikidata, FamilySearch, LOC, or VIAF).

## Prerequisites

- A person in your database
- The identifier value and scheme

## Attach the identifier

```bash
uv run genealogy identify <person_id> --scheme <scheme> --value <value> --source-id <who> --database <path>
```

Example:

```bash
uv run genealogy identify 6b2d288711e6ac23 --scheme wikidata --value Q12345 --source-id curator:you --database tutorial.duckdb
```

Output:

```
6b2d288711e6ac23 is wikidata Q12345
```

## Required flags

- `--scheme`: the identifier system. One of `wikidata`, `familysearch`, `loc`, `viaf`.
- `--value`: the identifier itself (e.g., `Q42`, `I7XF-RYK`)
- `--source-id`: who asserts this identifier (e.g., `curator:josh`, `wikidata-adapter`)

## What happens

The command writes a `person_identifier` row linking the local `person_id` to the external identifier. It also writes an `assertion` row recording who asserted the identifier and when.

The local `person_id` stays the primary key. The external identifier attaches to it, so a GEDCOM person and a Wikidata entity can be recognised as the same individual without either system owning the row.

## Scheme safety

Not every scheme is safe to match on globally. A GEDCOM xref is unique inside one file, so two sources both holding `@I1@` are strangers, not the same person. The join recipes in `joins/identity/` declare which schemes are globally unique and safe to match on.

## Next steps

- [Propose and decide a person match](user-propose-person-match.md)
