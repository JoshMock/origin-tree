# Run and satisfy the guardrails

The guardrails are mechanical checks that enforce the repo's invariants. They run on
every commit (fast checks) and every push (full suite). A fresh clone has to enable
the hooks once with `git config core.hooksPath .githooks`.

## Enable the hooks

```bash
git config core.hooksPath .githooks
```

Without this, the commit-msg, pre-commit and pre-push hooks do not run, and the
review protocol is silently bypassed. `check_git_hooks_enabled`
(`scripts/checks.py:350-363`) warns if the hooks are not enabled.

## Run the fast checks

```bash
uv run python scripts/checks.py
```

The fast checks run in seconds. They cover:

- Schema tables registered (`check_tables_registered`)
- Search blocks declare contract (`check_search_blocks_declare_contract`)
- Review claims trace to subject (`check_review_claims_trace_to_subject`)
- Manifest references exist (`check_manifest_references_exist`)
- Manifests well formed (`check_manifests_well_formed`)
- Mention predicates render (`check_mention_predicates_render`)
- README matches CLI (`check_readme_matches_cli`)
- README counts computed (`check_readme_source_counts`)
- Manifests declare licence (`check_manifests_declare_licence`)
- Recipes propose candidates (`check_recipes_propose_candidates`)
- No hardcoded endpoints (`check_no_hardcoded_endpoints`)
- Parameterized SQL (`check_parameterized_sql`)
- Print discipline (`check_print_discipline`)
- Modules have tests (`check_modules_have_tests`)
- Tests assert something (`check_tests_assert_something`)
- Git hooks enabled (`check_git_hooks_enabled`)
- AI tropes (advisory, never fatal)

If all pass, the output ends with `all guardrails passed`. If any fail, the output
names the check and says what the fix is. Fix what fails; do not reach for
`--no-verify`.

## Run the full suite

```bash
uv run python scripts/checks.py --full
```

The full suite adds:

- ruff check and ruff format
- pytest
- Dependency audit (pip-audit via uvx)
- Demo idempotency and report reproducibility (rebuilds the demo twice, compares
  row counts and the committed report byte-for-byte)
- Report render budget (one demo report render stays inside a 2.0s ceiling)

The full suite runs on pre-push. It takes longer because it rebuilds the database
and runs the test suite. The demo idempotency check skips with a warning when the
GEDCOM is not cached; run `make demo` once to create it.

## Run the test suite alone

```bash
uv run pytest -q
```

Or via Make:

```bash
make test
```

## Run everything via Make

```bash
make check
```

This runs pytest and then `scripts/checks.py --full`.

## Satisfy a failing check

Each failure names the file, line, and fix. Common failures:

- **Schema tables registered**: add the model to `TABLES` in `src/genealogy/models.py`
  and ensure the table name is the snake_case of the class name.
- **No hardcoded endpoints**: move the URL to the source manifest under `sources/`.
- **Parameterized SQL**: use a parameterized query
  (`conn.execute('... WHERE id = ?', [value])`). If the interpolation uses
  schema-sourced identifiers (table/column names), add a comment
  `# SQL_SCHEMA_IDENTIFIERS: <reason>` on the line before.
- **Print discipline**: return the data instead; formatting belongs in `cli.py`.
- **Modules have tests**: add `tests/test_<module>.py`, or add the module to
  `NO_TEST_ALLOWED` in `scripts/checks.py:40` with a reason.
- **Tests assert something**: add at least one `assert`, `pytest.raises`,
  `pytest.fail`, or `pytest.warns`.
- **README matches CLI**: add the subcommand to README.md.
- **README counts computed**: update the count sentence in README.md to match the
  number of manifests in `sources/`.
- **Recipes propose candidates**: add `output: candidate` to the recipe YAML.
- **Manifests well formed**: declare `id`, `title`, `kind`, `provider`,
  `acquisition.method`, `acquisition.urls`, `licence`, and ensure the `id` is unique.
- **Search blocks declare contract**: declare `url`, `params`, `results_path`,
  `record_kind`, `fields` (with `record_key`, `title`, and a link), and use only the
  placeholders the engine substitutes.

## The dependency audit

The dependency audit exports the lock and runs pip-audit through uvx. A known
advisory blocks the push. A failed audit run does too, and that includes a flaky
network. Retry on a flake; never reach for `--no-verify` to get past a failure you
have not understood. Where `uvx` is absent entirely the audit warns instead of
failing, so the gate stays usable with no network at all.

## Do not bypass the hooks

`git commit --no-verify` and `git push --no-verify` bypass the hooks. Do not use
them to get past a failure you have not understood. The hooks exist because the
failures they catch are silent rather than loud. A bypassed hook guards nothing.
