"""The rule that a claim's evidence has to be about the claim's subject.

The case these tests pin is a real one. On 2026-10-29 Josh read the page image
behind `reviews/sn84026561-1852-09-08-p3.yaml` and rejected claim
`obit-1852-09-08-4`: its quote (the Masonic funeral of a stranger) is verbatim
and contiguous in the page's OCR, printed immediately before the sentence that
names the subject, because the page is multi-column and the OCR's string order
interleaves the columns. Quoting accurately and attributing accurately are
different things, and only the second one failed.

Several tests below use the committed review file and its derived text rather
than a fixture, so the rule is measured against the page it was written for.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from genealogy.review import (
    DEFAULT_NEIGHBOURHOOD_WORDS,
    claims_outside_neighbourhood,
    identity_tokens,
    mentions,
    page_words,
    quote_span,
    quote_spans,
    same_token,
    tokens,
    unmet_review_requirements,
)

ROOT = Path(__file__).resolve().parent.parent
REVIEW = ROOT / "reviews" / "sn84026561-1852-09-08-p3.yaml"
DERIVED = ROOT / "reviews" / "ocr" / "sn84026561-1852-09-08-p3.txt"


def load_review() -> dict:
    return yaml.safe_load(REVIEW.read_text(encoding="utf-8"))


def derived_text() -> str:
    return DERIVED.read_text(encoding="utf-8")


def test_bracketed_repairs_are_not_matched_against_the_page() -> None:
    """`[resting]` is a reviewer's repair, not the page's word, so it is dropped."""
    assert tokens("their last [resting] place") == ["their", "last", "place"]


def test_identity_is_the_surname_not_every_word_of_the_name() -> None:
    """A page holds strangers called William; only the surname identifies."""
    assert identity_tokens("William Pitt Waugh", "Col. William P. Waugh") == {"waugh"}


def test_a_one_word_name_identifies_itself() -> None:
    assert identity_tokens("Madonna") == {"madonna"}


def test_an_initial_is_not_an_identity() -> None:
    """A bare initial appears by chance on any page, which would make the rule vacuous."""
    assert identity_tokens("J. Smith") == {"smith"}
    assert identity_tokens("W. P.") == set()


def test_ocr_damage_on_a_surname_still_counts_as_a_mention() -> None:
    assert same_token("wilkoboro", "wilkesboro") is False  # places are not our problem
    assert same_token("waugh", "waugh") is True


@pytest.mark.parametrize("word", ["laugh", "watch", "cough"])
def test_a_lookalike_word_is_not_a_mention_of_waugh(word: str) -> None:
    """The trap this rule fell into first: similarity alone read `laugh` as `Waugh`.

    A spurious mention makes the check silent about a claim that needs reading, so
    the matcher also requires the same first letter and a near-identical length.
    """
    assert same_token(word, "waugh") is False


def test_quote_span_locates_a_quote_and_reports_its_coverage() -> None:
    page = tokens("At his residence, near Wilkesboro, N. C., on the evening of the 14th ultimo.")
    span = quote_span("near Wilkesboro N C on the evening of the 14th", page)
    assert span is not None
    start, end, coverage = span
    assert (start, end) == (3, 13)
    assert coverage > 0.9


def test_a_quote_that_is_not_on_the_page_has_no_span() -> None:
    page = tokens("the rain in Spain falls mainly on the plain")
    assert quote_span("the Masonic Fraternity followed his remains", page) is None


def test_the_accepted_claims_pass_the_rule() -> None:
    """Three claims Josh accepted must not be reported, or the check is noise."""
    assert claims_outside_neighbourhood(load_review(), derived_text()) == []


def test_a_rejected_claim_is_left_alone() -> None:
    """The file's own rejected claim is skipped: a person already ruled on it."""
    review = load_review()
    rejected = [c for c in review["claims"] if c["review"]["status"] == "reject"]
    assert rejected, "the sample file is expected to hold the rejected claim"
    assert claims_outside_neighbourhood(review, derived_text()) == []


def test_the_rejected_claim_would_have_been_flagged_while_it_was_pending() -> None:
    """The regression that matters: the check fails the claim as the extraction wrote it.

    Same real page and same real quote, with the verdict removed. This is what the
    gate would have said to the extractor before a human read it.
    """
    review = load_review()
    target = next(c for c in review["claims"] if c["claim_id"] == "obit-1852-09-08-4")
    target["review"]["status"] = "pending"

    problems = claims_outside_neighbourhood(review, derived_text())

    assert len(problems) == 1
    message = problems[0]
    assert "obit-1852-09-08-4" in message
    assert "names no part of the subject" in message
    assert "before the page's first mention" in message


def test_the_claim_named_after_a_mention_of_the_subject_is_accepted() -> None:
    """A quote that does not name the subject is fine when the page named them just before.

    This is claim 3's shape: `[He] emigrated to [Wilkesboro]...` is a sentence of the
    same obituary, and rejecting it would push an extractor to pad quotes with a name
    to satisfy the rule.
    """
    review = load_review()
    page = derived_text()
    page_tokens = tokens(page)
    ids = identity_tokens(review["subject"]["canonical_name"], review["subject"]["source_name"])
    target = next(c for c in review["claims"] if c["claim_id"] == "obit-1852-09-08-3")
    span = quote_span(target["evidence_quote"], page_tokens)
    assert span is not None
    start = span[0]
    anchors = [position for position in mentions(page_words(page), ids) if position < start]

    assert anchors, "claim 3 is expected to sit after a mention of the subject"
    assert start - max(anchors) <= DEFAULT_NEIGHBOURHOOD_WORDS
    assert claims_outside_neighbourhood(review, page) == []


def test_a_quote_naming_the_subject_passes_wherever_it_sits() -> None:
    review = {
        "subject": {"canonical_name": "William Pitt Waugh"},
        "claims": [
            {
                "claim_id": "c1",
                "review": {"status": "pending"},
                "evidence_quote": "Col. Waugh was a native of York, now Adams county, Penn.",
            }
        ],
    }
    page = "unrelated filler " * 80 + "Col. Waugh was a native of York, now Adams county, Penn."
    assert claims_outside_neighbourhood(review, page) == []


def test_a_quote_before_any_mention_of_the_subject_is_flagged() -> None:
    """The shape of the rejected claim: the sentence is printed before he is named."""
    review = {
        "subject": {"canonical_name": "William Pitt Waugh"},
        "claims": [
            {
                "claim_id": "c2",
                "review": {"status": "pending"},
                "evidence_quote": "His remains were followed by the Masonic Fraternity.",
            }
        ],
    }
    page = (
        "His remains were followed by the Masonic Fraternity. "
        + "filler " * 20
        + "Col. Waugh died."
    )
    problems = claims_outside_neighbourhood(review, page)
    assert len(problems) == 1
    assert "names no part of the subject" in problems[0]


def test_a_quote_far_after_the_last_mention_of_the_subject_is_flagged() -> None:
    """Beyond the window the page has moved on to somebody else."""
    review = {
        "subject": {"canonical_name": "William Pitt Waugh"},
        "claims": [
            {
                "claim_id": "c3",
                "review": {"status": "pending"},
                "evidence_quote": "the deceased was widely respected in the county",
            }
        ],
    }
    page = (
        "Col. Waugh died last week. "
        + "filler " * (DEFAULT_NEIGHBOURHOOD_WORDS + 30)
        + "the deceased was widely respected in the county."
    )
    problems = claims_outside_neighbourhood(review, page)
    assert len(problems) == 1
    assert "past the 40-word" in problems[0]


def test_a_quote_that_is_not_on_the_page_is_flagged_as_untraceable() -> None:
    review = {
        "subject": {"canonical_name": "William Pitt Waugh"},
        "claims": [
            {
                "claim_id": "c4",
                "review": {"status": "accept"},
                "evidence_quote": "He was born in a house that does not appear in this newspaper.",
            }
        ],
    }
    problems = claims_outside_neighbourhood(review, "Col. Waugh died at his residence.")
    assert len(problems) == 1
    assert "is not on this page at all" in problems[0]


def test_a_page_that_never_names_the_subject_is_reported_once() -> None:
    review = {
        "subject": {"canonical_name": "William Pitt Waugh"},
        "claims": [
            {
                "claim_id": "c5",
                "review": {"status": "pending"},
                "evidence_quote": "some sentence here",
            }
        ],
    }
    problems = claims_outside_neighbourhood(review, "a page about an unrelated storm")
    assert len(problems) == 1
    assert "never names the subject" in problems[0]


def test_a_subject_with_no_usable_name_is_reported_rather_than_passed() -> None:
    review = {"subject": {"canonical_name": "W. P."}, "claims": []}
    problems = claims_outside_neighbourhood(review, "any page at all")
    assert len(problems) == 1
    assert "no usable name" in problems[0]


def test_a_review_file_with_no_derived_text_is_a_finding_not_a_skip() -> None:
    findings = unmet_review_requirements([("reviews/x.yaml", load_review())], lambda _label: None)
    assert len(findings) == 1
    assert "no derived OCR text" in findings[0]
    assert "derive_ocr.py" in findings[0]


def test_collected_findings_name_the_file_they_came_from() -> None:
    review = load_review()
    review["claims"][3]["review"]["status"] = "pending"
    findings = unmet_review_requirements(
        [("reviews/sn84026561-1852-09-08-p3.yaml", review)],
        lambda _label: derived_text(),
    )
    assert len(findings) == 1
    assert findings[0].startswith("reviews/sn84026561-1852-09-08-p3.yaml:")


def test_a_common_word_surname_does_not_count_as_a_mention() -> None:
    """The rule's worst hole: a subject called Wood, and a sentence about the wood.

    Measured by review 2026-10-30: with lower-case matching, "the wood was thick"
    five words before the quote anchored a claim about a stranger. A surname that is
    also an ordinary word (wood, brown, hill, day, king, young) made the rule
    vacuous, so a mention must now be written as a name on the page.
    """
    review = {
        "subject": {"canonical_name": "John Wood"},
        "claims": [
            {
                "claim_id": "c1",
                "review": {"status": "pending"},
                "evidence_quote": "His remains were followed by the Masonic Fraternity.",
            }
        ],
    }
    page = (
        "the wood was thick and dark. His remains were followed by the Masonic Fraternity. "
        + "filler " * 60
        + "John Wood died at home."
    )
    problems = claims_outside_neighbourhood(review, page)
    assert len(problems) == 1
    assert "before the page's first mention" in problems[0]


def test_a_lowercase_surname_elsewhere_does_not_anchor_a_claim() -> None:
    """A name written as an ordinary word is not the subject being named."""
    review = {
        "subject": {"canonical_name": "William Pitt Waugh"},
        "claims": [
            {
                "claim_id": "c1",
                "review": {"status": "pending"},
                "evidence_quote": "the deceased was widely respected in the county",
            }
        ],
    }
    page = "the waugh family bible was sold. " + "the deceased was widely respected in the county."
    problems = claims_outside_neighbourhood(review, page)
    assert len(problems) == 1
    assert "never names the subject as a name" in problems[0]


def test_a_quote_repeated_on_the_page_passes_where_any_copy_is_anchored() -> None:
    """The page repeats itself; the first occurrence is not the only one that counts.

    Measured by review 2026-10-30: a phrase in a masthead and again in the body made
    the rule report a claim that the second copy clearly belongs to.
    """
    review = {
        "subject": {"canonical_name": "William Pitt Waugh"},
        "claims": [
            {
                "claim_id": "c1",
                "review": {"status": "pending"},
                "evidence_quote": "the brethren at Charlotte",
            }
        ],
    }
    page = "the brethren at Charlotte. " * 50 + "Col. Waugh died. the brethren at Charlotte."
    assert claims_outside_neighbourhood(review, page) == []
    assert len(quote_spans("the brethren at Charlotte", tokens(page))) > 1


def test_a_short_quote_that_names_the_subject_is_not_called_untraceable() -> None:
    """A two-word quote is still on the page when both words are.

    Measured by review 2026-10-30: requiring a three-token run flagged "Col. Waugh"
    as absent from a page that says exactly that.
    """
    review = {
        "subject": {"canonical_name": "William Pitt Waugh"},
        "claims": [
            {"claim_id": "c1", "review": {"status": "pending"}, "evidence_quote": "Col. Waugh"}
        ],
    }
    assert claims_outside_neighbourhood(review, "Col. Waugh was a native of York.") == []


def test_a_quote_assembled_from_scattered_words_is_still_reported() -> None:
    """The trap this check nearly fell into: a manufactured occurrence anchored near
    the subject, which is what the real rejected claim looked like.

    An implementation that tries to align the quote at every candidate start can
    assemble half a quote out of words that merely sit near a mention of the subject
    and pass the claim. On the real page that silenced the one claim this rule exists
    for, so the words must be found in order, as a run.
    """
    review = {
        "subject": {"canonical_name": "William Pitt Waugh"},
        "claims": [
            {
                "claim_id": "c1",
                "review": {"status": "pending"},
                "evidence_quote": "His remains were followed to their last resting place",
            }
        ],
    }
    page = "Col. Waugh died yesterday. his remains were seen near the road. " + "filler " * 40
    problems = claims_outside_neighbourhood(review, page)
    # The guarantee is "reported", not "every stray word rejected": the rule's threshold
    # is that at least half the quote's words appear in order, and 3 of 11 does not reach
    # it. Whichever bucket it lands in, a claim this thin is never silently accepted.
    assert len(problems) == 1
    assert problems[0].startswith("c1:")


def test_one_level_of_nested_brackets_is_stripped() -> None:
    """`[corrected [sic]]` is one repair, not a repair plus a stray word."""
    assert tokens("word [a [b] c] word") == ["word", "word"]


def test_the_boundary_is_documented_as_tokens_after_the_mention() -> None:
    """pins the meaning of the window: the quote may begin window tokens after a mention."""
    review = {
        "subject": {"canonical_name": "William Pitt Waugh"},
        "claims": [
            {
                "claim_id": "c1",
                "review": {"status": "pending"},
                "evidence_quote": "the deceased was widely respected in the county",
            }
        ],
    }
    at_boundary = (
        "Waugh "
        + "filler " * (DEFAULT_NEIGHBOURHOOD_WORDS - 1)
        + "the deceased was widely respected in the county."
    )
    past_boundary = (
        "Waugh "
        + "filler " * DEFAULT_NEIGHBOURHOOD_WORDS
        + "the deceased was widely respected in the county."
    )
    assert claims_outside_neighbourhood(review, at_boundary) == []
    assert len(claims_outside_neighbourhood(review, past_boundary)) == 1
