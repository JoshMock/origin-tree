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
