# What the quality gates exist to prevent

`scripts/checks/` enforces the repo's invariants mechanically. The checks exist
because the failures they catch are silent rather than loud: a model with no table
loses its rows without an error, and an assertion without a source looks exactly like
one with a source.

## Silent row loss

A Pydantic model that exists in `src/genealogy/models.py` but is not registered in
`TABLES` has no table. The insert path iterates `TABLES`, so its rows vanish with no
error. `check_tables_registered` (`scripts/checks/`) imports the schema and
compares real objects against `TABLES`. It also checks that every table name is the
snake_case of its class name, so the mapping is never a second thing to remember.

A table with no primary key silently duplicates rows on re-run. `ON CONFLICT DO
NOTHING` needs the key to exist to conflict with anything. `PRIMARY_KEYS` in
`src/genealogy/schema.py:54-76` is the one place to look; a table absent from it gets
no key and stays as it was. The demo idempotency check
(`scripts/checks/`) rebuilds the demo twice and compares row counts; a
double ingest that duplicates rows passes every other check because nothing else
re-runs a pipeline and looks.

## Documented commands

Catalog counts are deliberately absent from the docs. A typed number in prose goes stale
the moment a manifest lands, so the hub's registry index is the only authoritative count.

`check_readme_matches_cli` reads the subcommand names out of `cli.py`'s parser
construction and asserts every one appears in README.md and docs/. A subcommand nobody
documents is a feature nobody can find.

## Unreachable documentation pages

The documentation site is built with MkDocs and published to GitHub Pages. MkDocs
builds a page that is absent from `mkdocs.yml`'s `nav` and logs it at INFO level, so
`mkdocs build --strict` stays green while a reader browsing the site cannot reach the
page. `check_docs_site` reads the nav and fails on any page under `docs/` it does not
name, then runs `mkdocs build --strict` to catch a nav entry pointing at a file that no
longer exists. A page nobody links to is a page nobody reads.

## Injection

SQL is parameterized; never an f-string or `.format()`. `check_parameterized_sql`
(`scripts/checks/`) walks the AST and refuses any f-string or `.format()`
that reaches `execute()`, including interpolation into a local variable that later
reaches execute. A regex that only looks at the call site misses the second case,
which is how `package.py`'s schema-sourced identifiers (table names, column names)
reached execute through a variable and defeated the old regex.

Schema-sourced identifiers are safe because they come from the canonical models, not
user input. But the check cannot tell the difference without a marker, so the marker
is required: a comment `# SQL_SCHEMA_IDENTIFIERS: <reason>` on the line before the
f-string or `.format()` call. Without the marker, the check fails and names the file,
line, and fix.

## Orphan modules

Every module has `tests/test_<module>.py`, or is in `NO_TEST_ALLOWED` with a reason.
`check_modules_have_tests` (`scripts/checks/`) enforces this. Not a
coverage claim — a discoverability one: the next change to a module knows where its
tests live.

Every test module asserts something. `check_tests_assert_something`
(`scripts/checks/`) walks the AST and counts `assert` statements and
`pytest.raises`/`pytest.fail`/`pytest.warns` calls. A test file that imports the
module and asserts nothing passes forever and hides the thing it was written to
protect.

## Terms a declared method would breach

`licence` says what may be done with a source; `acquisition.method` says how this project
reaches it. The two can contradict each other with every URL still answering: two
collections whose terms state "no mass downloading or scraping into any format" were
catalogued in one discovery run with `method: scrape`, where the probe badge was honest and
the method beside it recorded work the terms forbid.

`check_new_manifests_match_declared_method` (`scripts/checks/`) pairs a
`method: scrape` with a prohibition on harvesting quoted in the manifest's own
`licence.note`, in either order English writes it ("No unauthorized mass downloading or
scraping", "mass downloading ... is not permitted"), while reading "the terms do not
prohibit crawling" as the grant it is. It reads only the note the manifest carries, so a
ban stated on a page the manifest merely links to is invisible to it, and it holds only
manifests a branch adds: a check written after the catalog was built does not retroactively
re-judge a settled entry, and correcting one is a separate, reviewed change.

## A declared method with nothing that can read it

`acquisition.method` says how this project reaches a source, and a URL's `type` says what
answers. An `api` or `query_endpoint` entry promises a program structured records, while a
`landing_page` is a page for a person; a `search:` block is the generic engine's queryable
endpoint. A manifest can declare `method: api` beside none of those and contradict itself:
the GLO records host was catalogued that way, the probe saw HTTP 200, the badge was true,
and the capability beside it was false.

`check_manifests_declare_a_machine_interface` (`scripts/checks/`) runs every manifest
through the Pydantic `SourceManifest`, whose validator refuses `method: api` without a
machine interface and names the types that were declared. The fix is to declare the endpoint
a program actually queries, or to declare the method a person really uses (`manual`). It
holds every manifest, not only the ones a branch adds: a false `api` is a false claim
wherever it sits.

Every other rule a manifest must satisfy is declared on the model that reads its fields:
`WellFormedManifest`, `SearchBlock`, `Licence`, `ManifestIdentity`, `MentionRule`, and the
`NewSourceManifest`/`NewLicence` pair for the two rules that hold only manifests a branch
adds. A gate runs its model instead of hand-coding the rule, so there is one statement of the
rule and a failure reads like a type error.

## The review protocol

The git hooks enforce the review protocol. `.githooks/pre-commit` runs the fast
checks (invariants only, seconds, no network). `.githooks/pre-push` adds ruff and
pytest. `.githooks/commit-msg` refuses a code change without a `Reviewed-by:`
trailer naming the reviewer, and refuses `none`/`pending` as a reviewer name: a trailer
that names nobody attests to nothing. A `discovery/*` branch may carry
`Review-owed: Gate 2` until the chained reviewer job performs that review.

A fresh clone has to enable the hooks once with `git config core.hooksPath .githooks`.
Without it, the commit-msg, pre-commit and pre-push hooks do not run, and the review
protocol is silently bypassed. `check_git_hooks_enabled`
(`scripts/checks/`) warns if the hooks are not enabled. The same full suite also
runs on every pull request in `.github/workflows/checks.yml`, so the mechanical gate does
not depend on a contributor having installed the hooks locally.

The dependency audit is hard: a known advisory blocks the push. A failed audit run
does too, and that includes a flaky network. Retry on a flake; never reach for
`--no-verify` to get past a failure you have not understood.

## What the checks do not enforce

Some rules no check can enforce. AGENTS.md lists them:

- A provider's terms govern over its observed behaviour. A manifest's `licence`,
  `licence.note`, `auth` and `acquisition.note` record what the provider documents,
  never what a request happened to get away with. One mechanical slice of this is
  checked (`check_new_manifests_match_declared_method`); the rest, including a ban
  stated on a page the manifest only links to, stays hand work.
- Never invent a number. Thresholds, confidence values, date windows, sample sizes
  and anything customer-facing are Josh's decisions.
- README stays current. Any change that alters what the repo does updates README.md
  in the same commit.
- A branch merged into `main` is deleted, locally and remotely, in the session it is
  noticed.

The checks catch the mechanical half. The judgement half is the review protocol, and
it runs before the push.
