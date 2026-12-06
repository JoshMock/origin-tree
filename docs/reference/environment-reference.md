# Environment and configuration reference

Runtime requirements, build configuration, and tasks.

## Requirements

- Python 3.11 or later
- [uv](https://docs.astral.sh/uv/) package manager
- [mise](https://mise.jdx.dev/) task runner (for the demo and quality-gate tasks)

## Dependencies

From `pyproject.toml`:

| Package | Version | Purpose |
|---------|---------|---------|
| `duckdb` | >=1.0 | Database engine |
| `pydantic` | >=2.7 | Schema models |
| `pyyaml` | >=6.0.3 | YAML parsing |

### Development dependencies

| Package | Version | Purpose |
|---------|---------|---------|
| `mkdocs` | >=1.6.1 | Builds the documentation site from `docs/` |
| `pytest` | >=8.0 | Test runner |
| `ruff` | >=0.17.2 | Linter and formatter |

## Project metadata

```toml
[project]
name = "genealogy"
version = "0.1.0"
description = "Origin Tree — a genealogy data layer that keeps provenance on every assertion"
readme = "README.md"
requires-python = ">=3.11"
license = { text = "Apache-2.0" }
authors = [{ name = "Josh Mock" }]
```

## Entry point

The CLI entry point is defined in `pyproject.toml`:

```toml
[project.scripts]
genealogy = "genealogy.cli:main"
```

After `uv sync`, run the CLI with `uv run genealogy <command>`.

## Build system

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/genealogy"]
```

## Linting configuration

Ruff is configured in `pyproject.toml`:

```toml
[tool.ruff]
target-version = "py311"
line-length = 100

[tool.ruff.lint]
select = [
    "E",   # pycodestyle errors
    "F",   # pyflakes
    "W",   # pycodestyle warnings
    "I",   # import order
    "UP",  # pyupgrade
    "B",   # bugbear
    "C4",  # comprehension misuse
    "SIM", # simplifiable code
    "PTH", # pathlib over os.path
    "RET", # return discipline
    "RUF",
]
ignore = [
    "E501",  # line length (prose is the fix, not truncation)
]
```

## Testing configuration

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
```

## Tasks

The demo pipeline and the quality gates are mise tasks, defined in `mise.toml`.
`mise tasks` lists them.

### demo

Run the full demo pipeline offline and deterministically.

```bash
mise run demo
```

This:
1. Fetches the demo GEDCOM (if not already present)
2. Initialises a DuckDB database at `.cache/demo/demo.duckdb`
3. Ingests the GEDCOM
4. Renders the report for the person with the most assertions
5. Writes `demo/report.md` and `demo/report.html`

### demo-online

Run the demo plus networked cross-dataset beats.

```bash
mise run demo-online
```

This runs the offline demo first, then adds:
- Chronicling America newspaper mentions
- Wikidata beat against place QIDs

Outputs: `demo/report-online.md` and `demo/report-online.html`. Uses a separate database (`.cache/demo/demo-online.duckdb`) to keep the offline and online reports independent.

### fetch-demo-data

Fetch the demo GEDCOM dataset and verify its checksum.

```bash
mise run fetch-demo-data
```

Downloads the Waugh family GEDCOM (GPL-3.0, from the tidygedcom R package) into `.cache/demo/waugh.ged` and verifies its SHA-256 checksum.

### fetch-geonames

Fetch the GeoNames bulk dump (US) and admin code files.

```bash
mise run fetch-geonames
```

Downloads into `.cache/geonames/`:
- `US.zip`: GeoNames US dump
- `admin1CodesASCII.txt`: admin1 codes
- `admin2Codes.txt`: admin2 codes

### test

Run the test suite.

```bash
mise run test
```

Equivalent to `uv run pytest -q`.

### docs

Build the documentation site from `docs/` into `site/` with MkDocs.

```bash
mise run docs
```

Equivalent to `uv run mkdocs build --strict`. `mise run docs-serve` serves the site at
`http://127.0.0.1:8000` and reloads on edit. The site itself is deployed to GitHub Pages
by `.github/workflows/docs.yml`; see the [published site](https://joshmock.github.io/origin-tree/).

### export

Export the derived dataset as a Frictionless Data Package.

```bash
mise run export
```

Runs the demo first, then exports to `demo/package/`. Reload with:

```bash
uv run genealogy import-package demo/package --database <fresh.duckdb>
```

### check

Run every quality gate: the Python checks plus ruff, pytest and the dependency audit.

```bash
mise run check
```

A single gate is run by name, which is also its CI job:

```bash
mise run check:parameterized-sql
```

`mise run check:fast` runs just the fast checks (no network, no database, seconds).

### clean

Remove generated demo output and data cache.

```bash
mise run clean
```

Removes `.cache/` and `*.duckdb`.

### Listing tasks

```bash
mise tasks
```

## Environment variables

The CLI does not require environment variables for basic operation. Some adapters read environment variables for API keys:

- `NARA_API_KEY`: for the NARA Catalog adapter (free registration, 10,000 queries/month)

Other adapters are keyless.

## Database location

The database path is specified with `--database` on every command. Common locations:

- `.cache/demo/demo.duckdb`: the offline demo database
- `.cache/demo/demo-online.duckdb`: the online demo database
- `tutorial.duckdb`: a working database for tutorials
- `genealogy.duckdb`: a production database

## Quality gates

Run `mise run check:fast` to enforce the repo's invariants mechanically, or
`mise run check` for every gate.

The git hooks run the checks automatically:

```bash
git config core.hooksPath .githooks
```

Fast checks run on commit; the full set runs on push.

The full suite also runs on every pull request in `.github/workflows/checks.yml`, one job
per gate. The workflow fetches the demo GEDCOM with `mise run fetch-demo-data` first, so
the two checks that rebuild a database run rather than skip, then runs each
`mise run check:<name>`.
