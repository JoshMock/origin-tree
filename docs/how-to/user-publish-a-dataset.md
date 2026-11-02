# How to publish a derived dataset

Turn a local database into a Data Package other people can fetch, and an index
that tells them which version to fetch.

## Prerequisites

- A database with at least one claim in it (`genealogy ingest` or the demo)
- A directory to publish into - it does not have to be a git repository

## 1. Export the package

```bash
uv run genealogy export --database genealogy.duckdb hub/waugh-core
```

Output:

```
wrote hub/waugh-core (14 resource(s); 8 person, 18 event, ...; version sha256:1f0a...)
```

The `version` is a digest over the exported CSV files rather than a date or a
number you assign. Export the same database again and you get the same version;
change the data and you get a different one. That is what makes a published
dataset something a consumer can pin instead of something they hope has not
moved.

## 2. Index the hub directory

```bash
uv run genealogy registry hub
```

This writes `hub/index.json`, listing every package directory under `hub` with
the version it declares:

```json
{
  "profile": "origin-tree-registry-index",
  "count": 1,
  "packages": [
    {
      "name": "origin-tree-derived",
      "title": "Origin Tree derived data",
      "version": "sha256:1f0a...",
      "path": "waugh-core",
      "resources": 14
    }
  ]
}
```

Run it again after exporting another package; re-indexing an unchanged directory
produces byte-identical output, so a diff in the index means a dataset moved.

## 3. Verify a package you received

Every resource declares `hash` (MD5), `sha256`, and `bytes`. To check a file you
downloaded against what the package claims:

```bash
uv run python -c "import hashlib,pathlib;p=pathlib.Path('hub/waugh-core/person.csv');print(hashlib.sha256(p.read_bytes()).hexdigest())"
```

Compare that digest with the `sha256` field of the `person` resource in
`hub/waugh-core/datapackage.json`, and compare the file's size with `bytes`.

## What this does not do

The index is a file, not a service: nothing is hosted and nothing is uploaded.
Publish it the way you publish any other file - a git repository, a static site,
a shared drive - and anyone who can read it can see what exists and at which
version. Nothing here checks that a package's URL still resolves or that its
files still match their checksums; those are declared facts about the artifact,
not claims about where you got it.