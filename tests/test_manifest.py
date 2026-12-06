"""Tests for the manifest URL vocabulary: the shape every reader branches on.

The point of the type field is that a consumer can tell "the page answered" from "the endpoint
answered". These pin the strictness that makes that possible - a bare string is refused rather
than guessed at, an unknown type is refused rather than passed through, and an adapter that
wants records refuses to fall back to a landing page.
"""

from __future__ import annotations

import pytest

from genealogy.manifest import URL_TYPES, problems, query_url, urls_of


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
