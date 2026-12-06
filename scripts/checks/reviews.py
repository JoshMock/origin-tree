"""Gate: every claim in a review file is about the person the file names."""

from __future__ import annotations

from pathlib import Path

from . import ROOT, Failure


def _derived_review_text(stem: str) -> str | None:
    path = ROOT / "reviews" / "ocr" / f"{stem}.txt"
    return path.read_text(encoding="utf-8") if path.is_file() else None


def check_review_claims_trace_to_subject() -> None:
    """Every claim in a review file is about the person the file names.

    A reader can quote a page perfectly and still attach the sentence to the wrong
    person: on a multi-column newspaper page the OCR string order interleaves the
    columns, so a neighbouring death notice arrives in the middle of the subject's
    obituary. That happened here: claim `obit-1852-09-08-4` quoted the Masonic
    funeral of a stranger, and no check caught it, because the quote was verbatim.

    So a claim whose quote does not name the subject must sit within a few words
    after a place where the page does name them. A claim marked `reject` is left
    alone: a person has read the page and ruled, and re-reporting it every run
    teaches the reader to ignore this check.

    The rule reads the derived OCR text committed beside each review file, never
    the network: a pre-push gate that reaches loc.gov makes every push depend on
    loc.gov answering. A review file with no derived text is a failure rather than
    a skip: a skipped review file is an unchecked one.
    """
    import yaml

    from genealogy.review import unmet_review_requirements

    review_dir = ROOT / "reviews"
    pairs: list[tuple[str, dict]] = []
    malformed: list[str] = []
    for path in sorted(review_dir.glob("*.yaml")):
        label = str(path.relative_to(ROOT))
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as error:
            malformed.append(
                f"{label}: not valid YAML, so its claims were not checked: {error}. "
                "Fix the file rather than the check."
            )
            continue
        if data is not None and not isinstance(data, dict):
            malformed.append(
                f"{label}: a review file is a mapping with page/subject/claims, not "
                f"{type(data).__name__}; its claims were not checked."
            )
            continue
        pairs.append((label, data or {}))
    if malformed:
        # Reported rather than raised from inside the loop: the reader needs to know
        # which file is broken, not just that one of them is.
        raise Failure("\n".join(malformed))
    if not pairs:
        # An empty reviews/ is a legitimate state (the artifact arrives with the
        # extraction task), so this check simply has nothing to say.
        return
    problems = unmet_review_requirements(
        pairs, lambda label: _derived_review_text(Path(label).stem)
    )
    if problems:
        raise Failure("\n".join(problems))
