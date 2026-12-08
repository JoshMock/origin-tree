"""Tests for the manifest URL vocabulary: the shape every reader branches on.

The point of the type field is that a consumer can tell "the page answered" from "the endpoint
answered". These pin the strictness that makes that possible - a bare string is refused rather
than guessed at, an unknown type is refused rather than passed through, and an adapter that
wants records refuses to fall back to a landing page.
"""

from __future__ import annotations

import pytest

from genealogy.manifest import (
    URL_TYPES,
    Acquisition,
    Licence,
    ManifestIdentity,
    MentionRule,
    NewLicence,
    SearchBlock,
    WellFormedManifest,
    problems,
    query_url,
    urls_of,
)


def manifest(*entries: object, **extra: object) -> dict:
    return {"acquisition": {"method": "api", "urls": list(entries), **extra}}


def test_a_well_formed_list_comes_back_with_url_and_type() -> None:
    entries = urls_of(manifest({"url": "https://example.org/api", "type": "api"}))
    assert entries == [{"url": "https://example.org/api", "type": "api"}]


def test_an_empty_list_is_legal_and_empty() -> None:
    # urls: [] is how a source says "these records are only readable in a reading room".
    # What explains it is acquisition.note, which the quality gate checks, not this module.
    assert urls_of(manifest()) == []


def test_a_bare_string_is_refused() -> None:
    # The old shape. Accepting it would mean defaulting the type, which is the ambiguity the
    # field exists to remove.
    with pytest.raises(ValueError, match="each entry is a mapping"):
        urls_of(manifest("https://example.org/api"))


def test_an_unknown_type_is_refused_and_the_message_names_the_set() -> None:
    with pytest.raises(ValueError) as excinfo:
        urls_of(manifest({"url": "https://example.org/api", "type": "endpoint"}))
    message = str(excinfo.value)
    assert "endpoint" in message
    for kind in URL_TYPES:
        assert kind in message


def test_an_extra_key_is_refused() -> None:
    # A typo like "tpye" would otherwise be silently ignored and read as a missing type later.
    with pytest.raises(ValueError, match="unknown keys"):
        urls_of(manifest({"url": "https://example.org/api", "type": "api", "note": "x"}))


def test_a_non_http_url_is_refused() -> None:
    with pytest.raises(ValueError, match="no http"):
        urls_of(manifest({"url": "ftp://example.org/dump", "type": "download"}))


def test_a_missing_or_non_list_urls_field_is_refused() -> None:
    with pytest.raises(ValueError, match=r"acquisition\.urls is missing"):
        urls_of({"acquisition": {"method": "api"}})
    with pytest.raises(ValueError, match="it is a list"):
        urls_of({"acquisition": {"urls": "https://example.org/api"}})


def test_query_url_returns_the_api_entry_and_not_the_page() -> None:
    # The order in the manifest is a person's choice and not a signal, so the page being first
    # must not win. A source with both declares both, and the adapter takes the API.
    entries = [
        {"url": "https://example.org/", "type": "landing_page"},
        {"url": "https://example.org/api", "type": "api"},
    ]
    assert query_url(manifest(*entries)) == "https://example.org/api"


def test_query_url_refuses_a_page_only_manifest_instead_of_falling_back() -> None:
    # Falling back is how an adapter "works" by fetching HTML and finding nothing.
    with pytest.raises(ValueError, match="declares no queryable URL"):
        query_url(manifest({"url": "https://example.org/", "type": "landing_page"}))


def test_query_url_accepts_a_query_endpoint() -> None:
    # `api` and `query_endpoint` are both things a program queries; they differ in what a bare
    # request to them proves, which is the probe's business rather than a caller's.
    entries = [{"url": "https://example.org/interpreter", "type": "query_endpoint"}]
    assert query_url(manifest(*entries)) == "https://example.org/interpreter"


def test_a_manifest_declaring_two_queryable_urls_is_refused() -> None:
    # With two, the endpoint an adapter got would depend on list order - which is how the OHM
    # manifest's second `api` URL slipped past review once already. Refused by the accessor and
    # reported by the quality gate, from one message.
    entries = [
        {"url": "https://example.org/api", "type": "api"},
        {"url": "https://example.org/interpreter", "type": "query_endpoint"},
    ]
    with pytest.raises(ValueError, match="2 queryable URLs"):
        query_url(manifest(*entries))
    found = problems(manifest(*entries))
    assert len(found) == 1
    assert "queryable URLs" in found[0]


def test_query_url_refuses_an_empty_list() -> None:
    with pytest.raises(ValueError, match="no acquisition URLs"):
        query_url(manifest())


def test_problems_is_empty_for_a_good_manifest_and_names_the_fault_otherwise() -> None:
    assert problems(manifest({"url": "https://example.org/api", "type": "api"})) == []
    found = problems(manifest("https://example.org/api"))
    assert len(found) == 1
    assert "mapping" in found[0]


# Each rule that used to be hand-coded in scripts/checks now lives on a model. These pin the
# rule at the model, which is where a gate reads it, so the two cannot drift apart.


def _search_block(**overrides: object) -> dict:
    block: dict = {
        "url": "https://example.test/search",
        "params": {"q": "{name}", "limit": "{row_cap}"},
        "results_path": "results",
        "record_kind": "page",
        "fields": {"record_key": "id", "title": "title", "url": "url"},
    }
    block.update(overrides)
    return block


def test_acquisition_refuses_an_empty_url_list_without_a_note() -> None:
    # urls: [] is how a source says its records are only readable in a reading room; the note
    # is what turns the omission into a stated fact.
    with pytest.raises(ValueError, match="nothing says why"):
        Acquisition.model_validate({"method": "manual", "urls": []})
    Acquisition.model_validate({"method": "manual", "urls": [], "note": "reading room"})


def test_acquisition_refuses_a_url_template() -> None:
    with pytest.raises(ValueError, match="URL template"):
        Acquisition.model_validate(
            {"method": "api", "urls": [{"url": "https://x.test/{id}", "type": "api"}]}
        )


def test_acquisition_refuses_two_queryable_urls() -> None:
    entries = [
        {"url": "https://x.test/api", "type": "api"},
        {"url": "https://x.test/q", "type": "query_endpoint"},
    ]
    with pytest.raises(ValueError, match="2 queryable URLs"):
        Acquisition.model_validate({"method": "api", "urls": entries})


def test_search_block_refuses_a_missing_contract_key() -> None:
    block = _search_block()
    del block["results_path"]
    with pytest.raises(ValueError, match="results_path"):
        SearchBlock.model_validate(block)


def test_search_block_refuses_a_placeholder_the_engine_does_not_substitute() -> None:
    with pytest.raises(ValueError, match=r"\{nmae\}"):
        SearchBlock.model_validate(_search_block(params={"q": "{nmae}"}))


def test_search_block_refuses_a_result_with_no_link() -> None:
    block = _search_block()
    del block["fields"]["url"]
    with pytest.raises(ValueError, match=r"neither fields\.url nor search\.url_template"):
        SearchBlock.model_validate(block)


def test_search_block_refuses_an_unknown_response_format() -> None:
    with pytest.raises(ValueError, match="response_format"):
        SearchBlock.model_validate(_search_block(response_format="xml"))


def test_a_form_driven_search_block_skips_the_engine_contract() -> None:
    # FreeBMD posts a multipart form and has its own adapter; the generic engine never reads it.
    SearchBlock.model_validate({"form_url": "https://example.test/search.pl"})


def test_licence_refuses_an_unknown_status() -> None:
    with pytest.raises(ValueError):
        Licence.model_validate({"status": "maybe"})


def test_new_licence_requires_evidence_for_a_needs_check_status() -> None:
    with pytest.raises(ValueError, match="neither quotes"):
        NewLicence.model_validate({"status": "needs-check", "note": "research use"})
    NewLicence.model_validate(
        {"status": "needs-check", "note": "No explicit licence is published."}
    )


def test_manifest_id_must_match_the_filename_when_one_is_known() -> None:
    ManifestIdentity.model_validate({"id": "roll_book"}, context={"filename": "roll-book"})
    with pytest.raises(ValueError, match="hyphens replaced by underscores"):
        ManifestIdentity.model_validate({"id": "land_roll"}, context={"filename": "roll-book"})


def test_manifest_id_without_a_filename_context_is_not_compared() -> None:
    ManifestIdentity.model_validate({"id": "anything"})


def test_well_formed_manifest_requires_acquisition_urls() -> None:
    data = {
        "id": "x",
        "title": "X",
        "kind": "source",
        "provider": "P",
        "acquisition": {"method": "manual"},
        "licence": {"status": "open"},
    }
    with pytest.raises(ValueError, match=r"acquisition\.urls is missing"):
        WellFormedManifest.model_validate(data)


def test_mention_rule_refuses_mentioned_in_from_the_generic_engine() -> None:
    # The engine matches a name in the source's index without reading the record, so its hits
    # are leads; a manifest that claims a mention contradicts what the hit is.
    with pytest.raises(ValueError, match="name_lead"):
        MentionRule.model_validate(
            {
                "schema": {"mention_predicate": "mentioned_in"},
                "search": {"endpoint": "https://example.test/search"},
            }
        )


def test_mention_rule_refuses_a_predicate_the_report_cannot_label() -> None:
    with pytest.raises(ValueError, match="no label"):
        MentionRule.model_validate({"schema": {"mention_predicate": "nonsense"}})
    MentionRule.model_validate({"schema": {"mention_predicate": "name_lead"}})
