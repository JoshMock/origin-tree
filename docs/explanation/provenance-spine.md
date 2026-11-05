# The provenance spine

The one non-negotiable of this repo is that every derived claim traces back to the
source record it came from. The schema enforces it rather than documenting it, so a
change that loses a provenance link is a correctness bug that fails the build, not a
style question a reviewer might miss.

## The three layers

A fact in the database sits in one of three layers:

- **Source record.** The artifact that carries the evidence. A Chronicling America
  newspaper page, a Find a Grave memorial, a Wikidata claim. Stored in `record`
  (one row per artifact, keyed by `record_id`, which is a content hash over
  `source_id` and `record_key`), and its URL is the clickable citation.
- **Source block.** A raw unit *inside* a source file: one GEDCOM level-0 `INDI`
  or `FAM` block. Stored in `source_record` (one row per block, keyed by a
  content hash over `source_id` and the block's own pointer) with the block's raw
  text. Its `record_url` is nullable, because a block on disk has no address. An
  assertion's `source_record_id` points at one of these rows when the evidence is
  a unit inside a file rather than an openable artifact. The two tables stay
  separate so a GEDCOM block never invents a URL and a newspaper page never loses
  one.
- **Assertion.** A claim backed by a source record. One row per fact: subject,
  predicate, object, the source that asserted it, the record pointer inside that
  source, the confidence (`asserted`, `inferred`, `conflicting`), the method that
  produced it, and a creation timestamp. `assertion_id` is a content hash over
  `(subject, predicate, object, source)` as first written, so a review that rewrites
  the predicate keeps the same id and a re-run collides with the reviewed row instead
  of recreating it.
- **Derived entity.** A person, an event, a relationship. These carry no `source_id`
  and no single owner. They are assembled from assertions.

The assertion table is the only place provenance lives. `genealogy person <id>` walks
from the person to every assertion about them and prints the source record each one
names. A claim that reaches the report without a source pointer fails
`tests/test_golden_path.py::test_every_claim_printed_carries_its_source`.

## Why Person and Event are derived with no source_id

`Person` (`src/genealogy/models.py:25`) and `Event` (`src/genealogy/models.py:77`)
have no `source_id` field on purpose. The reason is multi-source merging.

A person described by two datasets arrives as two `person` rows with two ids. Each
row has its own assertions, each assertion names its own source. A curated
`person_link` says the two ids are one individual, and the report on either id shows
the other's evidence. If `Person` carried a `source_id`, the second dataset would
overwrite the first or the two would fight over who owns the row. Leaving the person
derived means a second dataset accumulates evidence rather than claiming ownership.

The same logic applies to `Event`. An event's `source_id` lives on the assertion
that links the person to it (`src/genealogy/ingest.py:23-26`), because the event
itself is shared across every person who participated in it.

Provenance belongs on the assertion, always. Adding a source pointer to `Person` or
`Event` breaks multi-source merging and is rejected at the schema level.

## How the report uses the spine

`genealogy report <id>` (`src/genealogy/report.py`) queries every assertion whose
`subject_id` is the person (or whose `object_id` is the person, for relationships
pointing at them). For each assertion it resolves the source record pointer and
prints the claim followed by a line starting `source ` that names the source id and
the record pointer. The test in `tests/test_golden_path.py:69-79` walks the report
lines and asserts every claim has a source line under it.

## What the guardrails enforce

- `check_tables_registered` (`scripts/checks.py:79-114`) imports the schema and
  compares real Pydantic models against `TABLES`. A model that exists but is not
  registered has no table, and the insert path iterates `TABLES`, so its rows vanish
  with no error. The check catches that.
- `check_parameterized_sql` (`scripts/checks.py:195-321`) walks the AST and refuses
  any f-string or `.format()` that reaches `execute()` unless marked with
  `# SQL_SCHEMA_IDENTIFIERS:`. Injection and hidden queries fail the build.
- `check_ingest_is_idempotent_and_reports_reproduce`
  (`scripts/checks.py:801-886`) rebuilds the demo twice and compares row counts,
  person ids, and the committed report byte-for-byte. A double ingest that duplicates
  rows passes every other check because nothing else re-runs a pipeline and looks.

## The content-hash id strategy

Ids are content hashes, not sequences. `assertion_id` hashes
`(subject, predicate, object, source)` (`src/genealogy/ingest.py:64-67`), so
re-running an import produces the same ids and a rebuilt database is comparison.
`person_id` is hashed from `(source, local record id)`, so the same person in two
datasets gets two ids until identity resolution exists. Source-scoped ids are honest
for a single-source import; they are not yet a merge story.

A content hash means a review that rewrites an assertion's predicate keeps the same
id. `genealogy accept-lead` and `reject-lead` rewrite the predicate and keep the id,
so re-running the writer collides with the reviewed row instead of recreating a claim
a human has already judged.
