# Demo report

The committed `report.md` and `report.html` are the output of `make demo` against
the Waugh family GEDCOM (GPL-3.0, from the tidygedcom R package, pinned by URL
and sha256 in the Makefile). They show one person's evidence-linked timeline —
every line traces to the source record it came from.

## What the demo shows

The pipeline fetches a single GEDCOM file, ingests it as one assertion per fact,
and renders the person with the most assertions. The report demonstrates the
provenance spine: a reader can check every claim against the source record the
citation names.

## What the demo deliberately does not show

The product's claim is that evidence assembled from *different* datasets joins
up — GEDCOM plus Wikidata plus a newspaper page — and the most interesting fact
in this dataset is the 1820 `Enslavement Article for Runaway/Fugitive` event,
which has a verified Chronicling America hit. `make demo` is offline and
repeatable, so it renders from the GEDCOM alone; the newspaper and Wikidata
beats are a separate, networked step (`genealogy chronicling <id>`,
`genealogy wikidata <qid>`) that is not part of the demo target. Running those
commands against the same database adds the cross-dataset citations the report
would then show. That target is a named gap for the plan.
