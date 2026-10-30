"""Rules for reading a review file against the OCR page it came from.

A review file (``reviews/*.yaml``) holds claims a reader (often a model) pulled
out of one page, each with the sentence it rests on. The reader can quote a page
perfectly and still attach the sentence to the wrong person: a multi-column
newspaper page interleaves its columns in the OCR string order, so a death notice
printed in the next column arrives in the middle of someone else's obituary. That
is a real error this repository made once (claim ``obit-1852-09-08-4``, rejected
by Josh on 2026-10-29 after reading the page image).

Two rules live here, and they catch different failures:

* :func:`quote_span` proves the quoted sentence is actually on the page, so a
  quote that was invented, silently completed, or copied from another page is
  caught. Note the limit this rule has: a *faithful* quote of the wrong person's
  sentence passes it, which is exactly what happened in the case above.
* :func:`claims_outside_neighbourhood` proves the sentence is about the subject,
  by requiring a claim whose quote does not name the subject to sit within
  :data:`DEFAULT_NEIGHBOURHOOD_WORDS` words after a place where the page does name
  them. A sentence printed before the subject is named anywhere belongs to
  somebody else. That is the form the rejected claim took.

What this deliberately does not do: decide. It reports claims for a person to
read. A human still flips ``review.status``; nothing here writes a verdict, and a
claim already marked ``reject`` is left alone because a person has ruled on it.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections.abc import Iterable

#: How far after a mention of the subject a quote may sit without naming them.
#: Measured, not guessed: on the page this rule was written for, the accepted
#: quotes sat 1, 8 and 20 words after a mention of the subject, and the rejected
#: one sat 17 words before the *first* mention on the page. 40 leaves room for a
#: long sentence while still sitting far inside the gap the rejected claim had.
DEFAULT_NEIGHBOURHOOD_WORDS = 40

#: A quote must match at least this share of its words, in order, inside the page
#: text. Low on purpose: the OCR is poor, so a faithful transcription still
#: disagrees with it on individual words. The rule is for quotes that are not on
#: the page at all, not for scoring transcription quality.
DEFAULT_MIN_QUOTE_MATCH = 0.5

#: Words that carry no identity, so they never count as naming the subject: a
#: title in a quote would otherwise satisfy the rule on its own ("Col." names
#: nobody).
HONORIFICS = frozenset(
    {
        "capt",
        "captain",
        "col",
        "colonel",
        "dr",
        "doctor",
        "esq",
        "gen",
        "general",
        "gov",
        "governor",
        "hon",
        "honourable",
        "honorable",
        "jr",
        "lady",
        "lieut",
        "lt",
        "maj",
        "major",
        "miss",
        "mr",
        "mrs",
        "ms",
        "prof",
        "professor",
        "rev",
        "reverend",
        "sen",
        "senator",
        "sgt",
        "sir",
        "sr",
    }
)

#: Shortest token that can name somebody. Two-letter initials are dropped: an
#: initial appears by chance on any page and would make the rule vacuous.
MIN_NAME_TOKEN = 3

#: How close two tokens must be before one is read as the other. Deliberately
#: strict, and gated on the first letter and the length: a word counts as a name
#: occurrence only if it starts the same and is nearly the same length. The loose
#: version of this rule (similarity alone, at 0.8) read "laugh" as "Waugh", and a
#: spurious mention makes the check *silent* about a claim that needs reading -
#: the one direction this rule must never fail in. A missed mention only costs the
#: reader a look at the page.
OCR_TOKEN_SIMILARITY = 0.85
OCR_TOKEN_LENGTH_SLACK = 1


def normalize_token(word: str) -> str:
    """Fold one word to the form both sides of a comparison are reduced to."""
    folded = unicodedata.normalize("NFKD", word)
    return re.sub(r"[^a-z0-9]+", "", folded.lower())


#: A bracketed editorial repair (``[resting]``, ``[He]``) plus one level of nesting.
#: Deeper nesting is not supported: a quote inside a quote inside a quote is not a
#: shape a review file has produced, and a regex that guessed at it would be harder
#: to read than the problem is worth.
BRACKETED = re.compile(r"\[(?:[^\[\]]|\[[^\[\]]*\])*\]")


def tokens(text: str) -> list[str]:
    """Split text into normalized words, dropping bracketed editorial repairs.

    Reviewer-visible brackets are how a review file marks a word the OCR got
    wrong (``[resting]``, ``[He]``). They are not on the page, so they cannot be
    matched against it and are removed rather than allowed to fail every quote
    that carries one.
    """
    return [
        token for token in (normalize_token(w) for w in BRACKETED.sub(" ", text).split()) if token
    ]


def page_words(text: str) -> list[tuple[str, str]]:
    """The page's words as ``(raw, normalized)`` pairs.

    The raw spelling is kept because capitalization is evidence: it is what tells
    a surname in a sentence from the same letters used as an ordinary word.
    """
    return [
        (raw, normalize_token(raw))
        for raw in BRACKETED.sub(" ", text).split()
        if normalize_token(raw)
    ]


def identity_tokens(*names: str | None) -> set[str]:
    """The tokens that identify a person on a page, from every form of their name.

    The surname, not every word of the name. A page holds strangers called
    William, and a rule anchored on given names answers "yes, the subject is
    named" to a mention of somebody else, which makes the check silent about the
    claim it exists to catch. The surname is the token that identifies, so a name
    with more than one word contributes its last token and a one-word name
    contributes itself. Both the canonical and the source spelling go in, because
    a page uses one and the database another. Honorifics and initials are dropped.
    """
    found: set[str] = set()
    for name in names:
        words = [
            token
            for token in tokens(name or "")
            if token not in HONORIFICS and len(token) >= MIN_NAME_TOKEN
        ]
        if words:
            found.add(words[-1])
    return found


def same_token(left: str, right: str) -> bool:
    """Whether two normalized tokens are the same word, tolerating OCR damage."""
    if left == right:
        return True
    shortest = min(len(left), len(right))
    if shortest < MIN_NAME_TOKEN or abs(len(left) - len(right)) > OCR_TOKEN_LENGTH_SLACK:
        return False
    if left[0] != right[0]:
        return False
    return difflib.SequenceMatcher(None, left, right).ratio() >= OCR_TOKEN_SIMILARITY


def quote_spans(
    quote: str, page_tokens: list[str], *, min_match: float = DEFAULT_MIN_QUOTE_MATCH
) -> list[tuple[int, int, float]]:
    """Every place the quote appears on the page: ``(start, end, coverage)`` list.

    Every place, not the first, because a page repeats itself: a phrase like "the
    brethren at Charlotte" appears in a masthead and again in the body. Reporting only
    the first occurrence told an extractor its quote was before the subject's obituary
    when another copy of the same sentence sat after it - a false finding, and false
    findings are how a check gets bypassed.

    ``coverage`` is the share of the quote's words found in order, so a caller can tell
    "on this page, transcribed with the usual OCR damage" from "not on this page". An
    empty list means no run of the quote was found at all.

    Found by diffing rather than by aligning the quote at every candidate start. An
    alignment tried at every position can assemble a half-matching quote out of words
    that are merely nearby, and a manufactured occurrence near a mention of the subject
    is exactly how this check goes quiet about the claim it exists to catch.
    """
    quote_tokens = tokens(quote)
    if not quote_tokens or not page_tokens:
        return []
    minimum_run = min(3, len(quote_tokens))

    spans: list[tuple[int, int, float]] = []
    remaining = page_tokens
    consumed = 0
    while remaining:
        span = _diffed_span(quote_tokens, remaining, minimum_run, min_match)
        if span is None:
            break
        start, end = span
        spans.append(
            (consumed + start, consumed + end, _coverage(quote_tokens, remaining, start, end))
        )
        consumed += end
        remaining = remaining[end:]
    return spans


def _coverage(quote_tokens: list[str], page_tokens: list[str], start: int, end: int) -> float:
    """The share of the quote's words that appear, in order, in one page window."""
    matcher = difflib.SequenceMatcher(None, quote_tokens, page_tokens[start:end], autojunk=False)
    return sum(block.size for block in matcher.get_matching_blocks()) / len(quote_tokens)


def _diffed_span(
    quote_tokens: list[str], page_tokens: list[str], minimum_run: int, min_match: float
) -> tuple[int, int] | None:
    """The next window of the page holding the quote, or ``None``.

    A window runs from the first matching run of words to the last, so a quote
    transcribed with gaps is read as one occurrence rather than several fragments.
    """
    matcher = difflib.SequenceMatcher(None, quote_tokens, page_tokens, autojunk=False)
    runs = [block for block in matcher.get_matching_blocks() if block.size >= minimum_run]
    if not runs:
        return None
    start = runs[0].b
    end = runs[-1].b + runs[-1].size
    if sum(block.size for block in runs) / len(quote_tokens) < min_match:
        return None
    return start, end


def quote_span(quote: str, page_tokens: list[str]) -> tuple[int, int, float] | None:
    """The first place the quote appears, or ``None`` if it does not."""
    spans = quote_spans(quote, page_tokens)
    return spans[0] if spans else None


def _looks_like_a_name(raw: str) -> bool:
    """Whether a word is written as a name: its first letter is a capital."""
    letters = [character for character in raw if character.isalpha()]
    return bool(letters) and letters[0].isupper()


def mentions(page_words: list[tuple[str, str]], names: set[str]) -> list[int]:
    """Word positions where the page names the subject.

    A match counts only if the page wrote it as a name. Without that, a subject
    called Wood is "named" by a sentence about the wood being thick, and the rule
    goes quiet about exactly the claim it exists to catch - the same failure as a
    stranger called William, one layer down.
    """
    if not names:
        return []
    return [
        index
        for index, (raw, normalized) in enumerate(page_words)
        if _looks_like_a_name(raw) and any(same_token(normalized, name) for name in names)
    ]


def _quotes_subject(quote: str, names: set[str]) -> bool:
    return any(same_token(token, name) for token in tokens(quote) for name in names)


def _summarize(quote: str, limit: int = 60) -> str:
    words = quote.split()
    joined = " ".join(words)
    return joined if len(joined) <= limit else joined[: limit - 3].rstrip() + "..."


def claims_outside_neighbourhood(
    review: dict,
    page_text: str,
    window: int = DEFAULT_NEIGHBOURHOOD_WORDS,
    min_match: float = DEFAULT_MIN_QUOTE_MATCH,
) -> list[str]:
    """Report claims whose evidence is not about the subject, in one page's terms.

    Returns one message per claim that needs a person to look at the page, in the
    words the reviewer needs: which claim, what was quoted, how far it sits from a
    mention of the subject. An empty list means every claim whose status is still
    open or accepted either names the subject in its quote or sits in the shadow of
    a place that does, and that every quote is really on the page.

    Claims already marked ``reject`` are skipped: a person has read the page and
    ruled, and re-reporting them every run would train the reader to ignore this.
    """
    words = page_words(page_text)
    page_tokens = [normalized for _raw, normalized in words]
    subject = review.get("subject") or {}
    names = identity_tokens(subject.get("canonical_name"), subject.get("source_name"))
    claims = review.get("claims") or []
    if not names:
        return [
            "subject declares no usable name, so no claim on this page can be traced to them "
            "- give subject.canonical_name or subject.source_name a name with letters in it"
        ]

    positions = mentions(words, names)
    problems: list[str] = []
    if not positions:
        return [
            "the page text never names the subject as a name, so no claim on it can be traced "
            "to them - check the derived text is for this page, that subject.source_name is the "
            "name the page uses, and that the OCR capitalises it"
        ]

    for claim in claims:
        status = ((claim.get("review") or {}).get("status") or "").strip().lower()
        if status == "reject":
            continue
        claim_id = claim.get("claim_id") or "(no claim_id)"
        quote = claim.get("evidence_quote") or ""

        spans = quote_spans(quote, page_tokens)
        if not spans:
            problems.append(
                f"{claim_id}: the quoted sentence is not on this page at all "
                f"(quoted: {_summarize(quote)!r}). Either the quote is wrong or the derived "
                "text is not the page it came from; a reader has to decide which."
            )
            continue
        credible = [span for span in spans if span[2] >= min_match]
        if not credible:
            coverage = max(span[2] for span in spans)
            problems.append(
                f"{claim_id}: only {coverage:.0%} of the quoted sentence appears on the page "
                f"(quoted: {_summarize(quote)!r}). Part of it may have been written rather "
                "than read."
            )
            continue

        if _quotes_subject(quote, names):
            continue

        # Any occurrence inside the subject's neighbourhood passes: the quote is on
        # the page more than once, and the reader is being asked whether *this* claim
        # is about the subject, not whether every copy of the sentence is.
        anchored = False
        for start, _end, _coverage in credible:
            preceding = [position for position in positions if position < start]
            if preceding and start - max(preceding) <= window:
                anchored = True
                break
        if anchored:
            continue

        # Nothing anchored, so report the placement that comes closest: "even the
        # best copy of this sentence sits here" is the honest thing to hand a reader.
        def distance(span: tuple[int, int, float]) -> int:
            preceding = [position for position in positions if position < span[0]]
            return span[0] - max(preceding) if preceding else 10**6

        best = min(credible, key=distance)
        preceding = [position for position in positions if position < best[0]]
        gap = best[0] - max(preceding) if preceding else None
        problems.append(
            f"{claim_id}: the quote names no part of the subject "
            f"({_summarize(quote)!r}) and sits "
            + (
                f"{gap} words after the nearest mention of them, past the {window}-word"
                if gap is not None
                else "before the page's first mention of them"
            )
            + " - on a multi-column page this is what a sentence about a neighbouring death "
            "looks like. Read the page: either reject the claim or quote the sentence that "
            "names the subject."
        )

    return problems


def unmet_review_requirements(
    reviews: Iterable[tuple[str, dict]],
    page_text_for,
) -> list[str]:
    """Collect :func:`claims_outside_neighbourhood` messages across review files.

    ``reviews`` is ``(label, review)`` pairs and ``page_text_for`` maps a label to
    the derived page text. A caller that cannot supply the text for a label says so
    through the message rather than skipping the file, because a skipped review file
    is an unchecked one.
    """
    problems: list[str] = []
    for label, review in reviews:
        text = page_text_for(label)
        if text is None:
            problems.append(
                f"{label}: no derived OCR text next to this review file, so its claims were "
                "not checked. Derive it with "
                f"`uv run python scripts/derive_ocr.py {label}` and commit the result."
            )
            continue
        problems += [
            f"{label}: {problem}" for problem in claims_outside_neighbourhood(review, text)
        ]
    return problems
