# Review files

A review file is the output of extraction, not a verdict. It lists the claims a
model or an agent read out of a source record, each with the evidence quote it
came from, and leaves `review.status` at `pending`. A human reads the file, flips
accepted claims to `accept`, and only then are the rows fit for ingest. Nothing
in this directory is loaded automatically.

The format is deliberately plain YAML: it diffs well in a pull request, a
genealogist can read it without tooling, and a rejected claim stays in the file
as a record of what was considered. A claim that is dropped without a trace is a
claim that gets re-extracted and re-argued later.

## Fields

- `page` — the source record: URL, title, publication date and the OCR file the
  text came from. The URL is the citation a report prints.
- `subject` — the local person the extraction is about, by `person_id`, plus the
  name the source used for them. The two often differ; keep both.
- `extraction` — who or what read the text, when, and how good the OCR was.
  `model: null` means an agent read it during development, so there is no
  per-run cost to reproduce the file.
- `claims` — one entry per proposed assertion. `kind` is `event`, `relationship`
  or `attribute`; `evidence_quote` is the sentence the claim rests on, copied
  from the OCR (with `[sic]` where the OCR is wrong, never silently corrected).
- `review.status` — `pending`, `accept` or `reject`. `reviewer` and `note` are
  filled in by the person reviewing.

## Why a file and not a command

The first version of extraction is a reading task, not a pipeline. A command
that ingested claims directly would turn a reading judgement into a silent data
change. A file makes the judgement visible, reviewable and reversible. Once the
format survives a few real obituaries, a loader can turn accepted claims into
canonical rows.

## The derived OCR text beside a review file

`reviews/ocr/<page>.txt` is the page's text, one line per OCR text block, with
`<page>.meta.yaml` recording the URL it came from and the sha256 of the bytes.
Generate it with:

```bash
uv run python scripts/derive_ocr.py reviews/<page>.yaml
```

It is committed rather than fetched because the check that reads it must run
offline: a pre-push gate that reaches loc.gov makes every push depend on loc.gov
answering, and a gate that flakes gets bypassed. Re-derive it and compare the
hash when a claim looks wrong — a mismatch means the upstream OCR changed.

## The check that a claim is about the subject

`check_review_claims_trace_to_subject` (in `scripts/checks.py`) reads every review
file and its derived text. A claim whose quote names no part of the subject must
sit within 40 words after a place where the page does name them; otherwise it is
reported for a person to read.

The rule exists because of a real error. Claim `obit-1852-09-08-4` quoted the
Masonic funeral of a *different* death announced immediately before the subject's,
and the quote is **verbatim and contiguous in the OCR** — the page is
multi-column, and the OCR's string order interleaves the columns. Quoting
accurately and attributing accurately are different things; a check that only
asks "are these words on the page" passes that claim.

Four deliberate limits, all of them measured rather than assumed:

- A claim already marked `reject` is not reported, because a person has read the
  page and ruled.
- The rule anchors on the **surname**, not every word of the name, so a page that
  mentions a stranger called William does not count as naming the subject.
- A mention counts only where the page wrote the name **as a name** (a capital).
  Without that, a subject called Wood is "named" by a sentence about the wood
  being thick, and the rule goes quiet about the claim it exists for. The cost is
  the other direction: a column the OCR lower-cased reports as never naming the
  subject, which is noisy but never silent.
- A quote counts as on the page when at least half its words appear there in
  order. It says "look at this page again", never "reject this claim" — the reader
  decides. A page that repeats a phrase is scanned for every occurrence of it, so
  a quote in a masthead and again in the body is not reported as misplaced.

