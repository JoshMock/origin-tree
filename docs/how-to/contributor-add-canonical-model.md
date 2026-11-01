# Add a canonical model and table without losing rows

The canonical schema is authored as Pydantic models in `src/genealogy/models.py`.
`src/genealogy/schema.py` generates SQL DDL from those models. A test asserts every
model field appears in its table's DDL, so adding a field without regenerating fails
the test run instead of drifting silently.

## Before you start

Decide whether the new table is a derived entity (like `Person` or `Event`, which
carry no `source_id`) or a provenance-bearing row (like `Assertion` or `PersonName`,
which carry `source_id`). A derived entity with a `source_id` breaks multi-source
merging. A provenance-bearing row without a `source_id` loses the provenance link.

## 1. Add the model

Add a Pydantic model to `src/genealogy/models.py`. Follow the existing conventions:

- `model_config = ConfigDict(extra="forbid")` — reject unknown fields.
- Fields are typed: `str` becomes `TEXT NOT NULL`, `str | None` becomes nullable
  `TEXT`. `float` becomes `DOUBLE`, `int` becomes `BIGINT`, `bool` becomes `BOOLEAN`.
- Time windows (`valid_from`, `valid_to`) are part of the primary key when the same
  entity can hold the same relationship in different periods. Empty string means
  "unknown or unbounded"; an empty string is a value the key can hold, where NULL
  could not be part of a key at all.

```python
class MyNewTable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    my_id: str
    some_field: str
    optional_field: str | None = None
    source_id: str
    created_at: str
```

## 2. Register the model in TABLES

Add the model to `TABLES` at the bottom of `src/genealogy/models.py:334-349`. The
table name must be the snake_case of the class name: `MyNewTable` becomes
`my_new_table`. `check_tables_registered` (`scripts/checks.py:79-114`) enforces
this. A model that exists but is not registered has no table, and the insert path
iterates `TABLES`, so its rows vanish with no error.

```python
TABLES: tuple[tuple[str, type[BaseModel]], ...] = (
    # ... existing tables ...
    ("my_new_table", MyNewTable),
)
```

Place the new table in dependency-free order. A table that references another table
(by foreign key or join) must come after it.

## 3. Declare the primary key

Add the table to `PRIMARY_KEYS` in `src/genealogy/schema.py:54-76`. The key is a
tuple of columns already `NOT NULL`. Every key is a tuple of columns already
``NOT NULL``, so declaring one changes no data.

```python
PRIMARY_KEYS: dict[str, tuple[str, ...]] = {
    # ... existing keys ...
    "my_new_table": ("my_id",),
}
```

Without a key a plain `INSERT` has nothing to conflict with, so re-running an
adapter silently duplicated its rows. With a key the same re-run is a no-op, which
is what the join recipes already promise.

A table absent from `PRIMARY_KEYS` gets no key and stays as it was. If you are
adding a table that will be inserted by an adapter, declare a key.

## 4. Update the insert path

If the new table is populated by an adapter, update the adapter to write rows into
it via the `IngestResult` dataclass (`src/genealogy/ingest.py:70-102`). Add a field
to `IngestResult` for the new table's rows, and update `insert()` in
`src/genealogy/ingest.py` to write them.

The insert must use `ON CONFLICT DO NOTHING` so re-running the adapter is a no-op.
The conflict is on the primary key, so the key must exist.

## 5. Write the tests

Create `tests/test_my_new_table.py` (or extend an existing test file). The test
file must assert something. Test:

- The model round-trips through the DDL. `tests/test_schema.py` asserts every model
  field appears in its table's DDL; extend it if needed.
- The insert path writes rows and re-running is a no-op.
- The primary key prevents duplicates.

## 6. Run the guardrails

```bash
uv run python scripts/checks.py
```

The fast checks run in seconds. `check_tables_registered` asserts the model is in
`TABLES` and the table name is the snake_case of the class name. If it passes,
commit. The pre-push hook runs the full suite, including the demo idempotency check,
which rebuilds the database twice and compares row counts.

## 7. Migrate existing databases

`CREATE TABLE IF NOT EXISTS` means an existing database does not gain the new table
automatically. For a database someone keeps, `genealogy migrate` upgrades it in
place. For a throwaway database, rebuild from scratch:

```bash
rm <path> && uv run genealogy init --database <path>
```

`genealogy migrate` refuses rather than inventing a value when a new NOT NULL column
needs one. Supply the value with `--set table.column=value`.
