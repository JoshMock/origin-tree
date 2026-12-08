"""The quality-gate registry: one entry per gate.

Every gate is independently runnable: ``mise run check:<name>`` (or
``uv run python -m scripts.checks <name>``) runs exactly one, which is how a failing
gate is reproduced locally and rerun in CI. ``group`` is ``fast`` (no network, seconds)
or ``full`` (rebuilds a database, runs a tool, or reaches the network).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from . import (
    check_manifest_ids_match_filenames,
    check_manifest_references_exist,
    check_manifests_declare_a_machine_interface,
    check_new_licences_cite_evidence,
    check_new_manifests_match_declared_method,
)
from .demo import check_ingest_is_idempotent_and_reports_reproduce, check_report_render_budget
from .docs import check_date_precision_vocabulary, check_docs_site, check_readme_matches_cli
from .manifests import (
    check_manifests_declare_licence,
    check_manifests_well_formed,
    check_mention_predicates_render,
    check_recipes_propose_candidates,
    check_search_blocks_declare_contract,
)
from .models import check_tables_registered
from .repo_health import (
    check_ai_tropes,
    check_git_hooks_enabled,
    check_modules_have_tests,
    check_tests_assert_something,
)
from .reviews import check_review_claims_trace_to_subject
from .source_code import (
    check_no_hardcoded_endpoints,
    check_parameterized_sql,
    check_print_discipline,
)


@dataclass(frozen=True)
class QualityGate:
    """One check: a name (also its mise target), a label, and the callable that runs it."""

    name: str
    label: str
    description: str
    run: Callable[[], None]
    group: str = "fast"
    advisory: bool = False


#: Every gate, in the order the suite runs and reports them.
CHECKS: tuple[QualityGate, ...] = (
    QualityGate(
        "schema-tables-registered",
        "schema tables registered",
        "every model is registered in TABLES and the table name follows the class",
        check_tables_registered,
    ),
    QualityGate(
        "search-blocks-declare-contract",
        "search blocks declare contract",
        "a manifest's search: block supplies every key the generic engine reads",
        check_search_blocks_declare_contract,
    ),
    QualityGate(
        "review-claims-trace-to-subject",
        "review claims trace to subject",
        "every claim in a review file is about the person the file names",
        check_review_claims_trace_to_subject,
    ),
    QualityGate(
        "manifest-references-exist",
        "manifest references exist",
        "every sources/ or joins/ path a module names exists",
        check_manifest_references_exist,
    ),
    QualityGate(
        "manifests-well-formed",
        "manifests well formed",
        "every manifest declares the fields the tooling reads, and its id is unique",
        check_manifests_well_formed,
    ),
    QualityGate(
        "mention-predicates-render",
        "mention predicates render",
        "a manifest's mention_predicate has a label the report can render",
        check_mention_predicates_render,
    ),
    QualityGate(
        "readme-matches-cli",
        "readme matches cli",
        "every CLI subcommand appears in README.md or docs/",
        check_readme_matches_cli,
    ),
    QualityGate(
        "date-precision-vocabulary",
        "date precision vocabulary",
        "every date_precision the parser emits is listed in the schema reference",
        check_date_precision_vocabulary,
    ),
    QualityGate(
        "docs-site",
        "docs site",
        "every docs page is in the mkdocs nav and the site builds",
        check_docs_site,
    ),
    QualityGate(
        "manifests-declare-licence",
        "manifests declare licence",
        "every manifest declares licence.status (open / restricted / needs-check)",
        check_manifests_declare_licence,
    ),
    QualityGate(
        "new-licences-cite-evidence",
        "new licences cite evidence",
        "a new needs-check manifest quotes its licence or says there is none",
        check_new_licences_cite_evidence,
    ),
    QualityGate(
        "new-methods-honour-their-terms",
        "new methods honour their terms",
        "a new manifest declaring method: scrape must not quote terms forbidding harvesting",
        check_new_manifests_match_declared_method,
    ),
    QualityGate(
        "manifests-declare-machine-interface",
        "manifests declare a machine interface",
        "a manifest declaring method: api must declare a queryable URL",
        check_manifests_declare_a_machine_interface,
    ),
    QualityGate(
        "manifest-ids-match-filenames",
        "manifest ids match filenames",
        "a manifest's id matches its filename (hyphens replaced by underscores)",
        check_manifest_ids_match_filenames,
    ),
    QualityGate(
        "recipes-propose-candidates",
        "recipes propose candidates",
        "every join recipe declares a strategy and output: candidate",
        check_recipes_propose_candidates,
    ),
    QualityGate(
        "no-hardcoded-endpoints",
        "no hardcoded endpoints",
        "source endpoints live in manifests, never in source code",
        check_no_hardcoded_endpoints,
    ),
    QualityGate(
        "parameterized-sql",
        "parameterized SQL",
        "no f-string or .format() reaches SQL without the schema-identifier marker",
        check_parameterized_sql,
    ),
    QualityGate(
        "print-discipline",
        "print discipline",
        "library modules return values; only cli.py prints",
        check_print_discipline,
    ),
    QualityGate(
        "modules-have-tests",
        "modules have tests",
        "every module has tests/test_<module>.py or is in NO_TEST_ALLOWED",
        check_modules_have_tests,
    ),
    QualityGate(
        "tests-assert-something",
        "tests assert something",
        "every test module asserts behaviour",
        check_tests_assert_something,
    ),
    QualityGate(
        "git-hooks-enabled",
        "git hooks enabled",
        "git core.hooksPath is set to .githooks",
        check_git_hooks_enabled,
    ),
    QualityGate(
        "ai-tropes",
        "ai tropes",
        "advisory report of AI writing habits in the pending change",
        check_ai_tropes,
        advisory=True,
    ),
    QualityGate(
        "ingest-idempotent",
        "ingest idempotent and reports reproduce",
        "double ingest leaves rows unchanged and the committed reports match a fresh render",
        check_ingest_is_idempotent_and_reports_reproduce,
        group="full",
    ),
    QualityGate(
        "report-render-budget",
        "report render budget",
        "one demo report render stays inside the 2.0s ceiling",
        check_report_render_budget,
        group="full",
    ),
)
