# How to add a source from the catalog

Use a catalogued source in your workflow. The catalog holds source descriptors grouped by country and kind.

## List the catalog

The catalog lives in `sources/`. Each subdirectory groups sources by country (`us/`, `uk/`, `ca/`, etc.) and kind (`censuses/`, `vital-records/`, `newspapers/`, etc.).

To see the catalog structure:

```bash
ls sources/
ls sources/us/
ls sources/us/censuses/
```

## Read a source manifest

Each source is a YAML file. Read it to understand what the source offers:

```bash
cat sources/chronicling-america.yaml
```

The manifest declares:

- `id`: the source ID (e.g., `chronicling_america`)
- `title`: human-readable name
- `kind`: `source`
- `provider`: who provides the data
- `acquisition.method`: how to get the data (`api`, `bulk_download`, etc.)
- `acquisition.urls`: list of URLs, each with a `url` and `type` (`api`, `query_endpoint`, `download`, `landing_page`)
- `licence.status`: `open`, `restricted`, or `needs-check`
- `coverage`: dates, places, and entities covered
- `schema`: how the source's fields map to canonical tables

## Use a source

Different sources have different adapters:

- **Chronicling America**: `uv run genealogy chronicling <person_id> --database <path>`
- **Wikidata**: `uv run genealogy wikidata <qid> --database <path>`
- **VIAF**: `uv run genealogy viaf "<name>" --database <path>`
- **GND**: `uv run genealogy gnd <person_id> --database <path>`
- **GeoNames**: `uv run genealogy geonames [<person_id>] --database <path>`
- **OpenHistoricalMap**: `uv run genealogy ohm "<place>" --date <year> --bbox <bbox> --database <path>`
- **NYC Hart Island burials**: `uv run genealogy nyc-burials <person_id> --database <path>`
- **FreeBMD**: `uv run genealogy freebmd <person_id> --database <path>`
- **USGenWeb Cemeteries**: `uv run genealogy usgenweb <person_id> --database <path>`

Sources with a `search:` block in their manifest work through the generic search engine:

```bash
uv run genealogy search <person_id> --source <source_id> --database <path>
```

## Check what is not served

To see catalogued sources that have no adapter and no search block:

```bash
uv run genealogy backlog
```

To narrow to manifests declaring an API:

```bash
uv run genealogy backlog --method api
```

## Probe source URLs

To check the freshness of every source URL:

```bash
uv run genealogy probe
```

This HEADs every URL declared in the source manifests and writes `catalog/index.json`. To see what would be probed without making network calls:

```bash
uv run genealogy probe --dry-run
```

## Adding a new source

Adding a new source is a data change, not a code change. Create a YAML file in `sources/<country>/<kind>/` following the manifest format. See the [manifest reference](../reference/manifest-reference.md) for the full field list.
