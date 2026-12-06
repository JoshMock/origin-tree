# Debug a provenance gap

A provenance gap is a claim that reaches the report without a source pointer. The
one non-negotiable of this repo is that every derived claim traces back to the source
record it came from. A gap is a correctness bug, not a style question.

## Symptoms

- `genealogy person <id>` prints a claim with no `source ` line under it.
- `tests/test_golden_path.py::test_every_claim_printed_carries_its_source` fails.
- The report renders, but a line is missing its citation.

## 1. Find the claim

Run the report and look for a claim with no source line under it:

```bash
uv run genealogy person <id> --database <path>
```

Every claim line starts with two spaces. Every source line starts with `source `.
Walk the output and find a claim that is not followed by a source line.

## 2. Trace the assertion

Query the database to find the assertion that produced the claim:

```bash
uv run python -c "
import duckdb
conn = duckdb.connect('<path>')
rows = conn.execute('''
    SELECT assertion_id, subject_id, predicate, object_id, source_id, source_record_id
    FROM assertion
    WHERE subject_id = '<id>' OR object_id = '<id>'
    ORDER BY assertion_id
''').fetchall()
for row in rows:
    print(row)
conn.close()
"
```

Look for an assertion with a NULL `source_id` or `source_record_id`. An assertion
without a source is the gap.

## 3. Find where the assertion was written

The assertion's `method` field names the adapter or pipeline that produced it. Search
the code for the method name:

```bash
grep -r "method.*=.*'<method>'" src/genealogy/
```

The adapter is where the assertion was written. Look for the code path that creates
the assertion and check whether it sets `source_id` and `source_record_id`.

## 4. Fix the adapter

The adapter must set `source_id` (the source manifest's id) and `source_record_id`
(the pointer into the source) on every assertion it writes. The `IngestResult`
dataclass (`src/genealogy/ingest.py:70-102`) carries the rows; the adapter
populates them.

If the adapter reads from a manifest, the `source_id` is the manifest's `id` field.
What `source_record_id` should hold depends on the source kind:

- **A unit inside a local file** (a GEDCOM `INDI`/`FAM` block): the
  `source_record_id` of the row the adapter wrote to `source_record`, which is a
  content hash over `(source_id, record_key)`. Do not put the raw xref (`@I1@`) in
  the column — that string does not resolve to a row.
- **An external artifact** (a LOC page URL, a Wikidata claim reference URL): the
  artifact's own identifier, as before.

To confirm a GEDCOM pointer resolves, join it:
`SELECT a.assertion_id, s.record_key FROM assertion a LEFT JOIN source_record s
USING (source_record_id) WHERE s.source_record_id IS NULL;` — any row returned is a
pointer with no source record behind it.

## 5. Check the insert path

The insert path in `src/genealogy/ingest.py` writes the rows to the database. Check
that it does not drop the `source_id` or `source_record_id` fields. The `Assertion`
model (`src/genealogy/models.py:120-141`) declares `source_id` as NOT NULL and
`source_record_id` as nullable. An assertion without a `source_id` fails at insert
time; an assertion without a `source_record_id` inserts but the report cannot cite
it.

## 6. Run the golden path test

```bash
uv run pytest tests/test_golden_path.py -v
```

The test walks the report lines and asserts every claim has a source line under it.
If it passes, the gap is closed.

## 7. Run the quality gates

```bash
uv run python -m scripts.checks --full
```

The demo idempotency check rebuilds the database twice and compares the committed
report byte-for-byte. If the report changed (because a claim now has a source line),
the check fails. Re-run `make demo` and commit the updated artifact in the same
commit as the fix.

## Common causes

- **The adapter forgets to set `source_id`.** The assertion is written without a
  source. Fix: set `source_id` to the manifest's id.
- **The adapter forgets to set `source_record_id`.** The assertion is written with a
  source but no record pointer. The report prints `source <source_id>` but no record
  id. Fix: set `source_record_id` to the source's own identifier for the record.
- **The insert path drops the field.** The adapter sets the field, but the insert
  path does not include it in the INSERT statement. Fix: add the field to the INSERT.
- **The model does not declare the field.** The `Assertion` model does not have a
  `source_id` field. Fix: add the field to the model. (This is unlikely; the model
  already declares it.)
- **A review rewrites the predicate and loses the source.** `genealogy accept-lead`
  and `reject-lead` rewrite an assertion's predicate and keep the id. If the rewrite
  drops the `source_id`, the provenance is lost. Fix: ensure the rewrite keeps the
  `source_id`.

## The test that catches it

`tests/test_golden_path.py::test_every_claim_printed_carries_its_source` walks the
report lines and asserts every claim has a source line under it. If a gap exists,
this test fails. Run it after every change to an adapter or the insert path.
