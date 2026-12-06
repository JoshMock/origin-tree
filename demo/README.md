# Demo report

The committed `report.md` and `report.html` are the output of `mise run demo` against
the Waugh family GEDCOM (GPL-3.0, from the tidygedcom R package, pinned by URL
and sha256 in `mise.toml`). They show one person's evidence-linked timeline —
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
which has a verified Chronicling America hit. `mise run demo` is offline and
repeatable, so it renders from the GEDCOM alone; the newspaper and Wikidata
beats are a separate, networked step (`genealogy chronicling <id>`,
`genealogy wikidata <qid>`) that is not part of the demo target. Running those
commands against the same database adds the cross-dataset citations the report
would then show.

## demo-online

`mise run demo-online` runs the offline demo first, then adds the networked beats:

1. **Chronicling America beat.** Searches the Library of Congress's Chronicling
   America collection for mentions of the demo person's name across a ±2-year
   window around their known event dates. Keeps only pages whose OCR actually
   contains the name, and records each as a `page` row plus a
   `person --mentioned_in--> page` assertion. The report then shows the
   newspaper mentions with clickable LOC URLs beside the GEDCOM events they
   corroborate.

2. **Wikidata beat.** Fetches the four place QIDs the demo person's events name
   (Adams County PA, Alexandria VA, Wilkes County NC, Wilkesboro NC). The
   adapter imports entities whose P31 (instance of) includes Q5 (human) as
   person rows; entities with a P31 that does not include Q5 become place rows
   with coordinates (P625) and parent place (P131) when the parent is also in
   the batch. The four place QIDs therefore land as four place rows, each with
   coordinates and a provenance assertion tracing back to the QID. The adapter
   also fetches coordinates for referenced places (from P19/P20 claims on
   persons), so stub place rows are not coordinate-less.

The outputs are `demo/report-online.md` and `demo/report-online.html`, committed
so a reader can see the cross-dataset report without running anything. The
DuckDB file is not committed (it is gitignored).

### What is pinned and why

The demo's narrative depends on one specific Chronicling America page: the
1820-03-20 Alexandria gazette & daily advertiser, image 3, whose LOC page id is
`sn83026170/1820-03-20`. The OCR snippet is the runaway-enslavement advert
signed "WILLIAM WAUGH" — the one fact in the dataset with a real newspaper hit,
and the cross-dataset claim the demo is meant to show. `mise.toml` pins that
page id, and `scripts/verify_demo_online.py` fails the build when it is absent
from the rendered report. If the LOC collection changes or the adapter
regresses, the failure is visible rather than silent.

The observed mention count (38 as of 2026-10-27) is reported but not enforced:
LOC re-indexes over time, so the count is not deterministic in the way the
offline demo is. A mismatch warns rather than fails.

### What demo-online needs

- The network (Chronicling America and Wikidata APIs).
- `mise run demo-online` is not a dependency of `demo`, `check` or `test`, and its
  task description says it needs the network.
- The offline `mise run demo` stays byte-identical across runs; `demo-online` is
  not deterministic in the offline sense.
