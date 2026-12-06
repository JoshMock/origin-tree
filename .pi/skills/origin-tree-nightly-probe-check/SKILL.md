---
name: origin-tree-nightly-probe-check
description: Check the nightly source-freshness probe results for the Origin Tree genealogy catalog. Reads the probe branch snapshot and reports actionable failures. Use when you need to review probe results manually.
---
# Origin Tree Nightly Probe Check

This skill reads the latest probe snapshot from the `probe` branch and writes a short report for Josh (Matrix DM style: bold, no tables, under 150 words unless a source newly failed).

## When to use

- Manual probe review (the scheduled job is paused)
- Investigating a specific source failure
- Verifying a source recovery

## Inputs

- Repo: `/opt/data/home/Code/origin-tree`
- Probe branch: `origin/probe` (holds `probe/summary.md` and `probe/index.json`)
- Previous report context (for change detection)

## Procedure

1. Fetch the probe branch snapshot:
   ```bash
   git fetch origin probe:probe 2>/dev/null || git fetch origin
   ```
2. Read `probe/summary.md` and `probe/index.json`
3. Compare against previous run (if available) to detect changes
4. Write report covering:
   - Any source with `freshness: failed` — name it, give the reason, one-sentence action
   - Any source whose verdict CHANGED since previous report
   - `unknown` is NOT a failure — mention only when its set changed
   - If nothing failed and nothing changed: one line saying so and stop
5. Do NOT commit, push, or edit anything in the repo — this is read-only

## Notes

- The GitHub Actions workflow `nightly source probe` is disabled at the repo level (since 2026-11-10). The `probe` branch holds the 2026-11-09 snapshot and goes stale.
- A probe from GitHub's runners is not a probe from a laptop: on 2026-11-10 the same catalog answered 3 failures locally and 4 from Actions; the extra one (`arolsen_archives`) was a connection reset that did not reproduce off-runner. A failure reported there needs a local re-run before it is believed.
- Results land on the `probe` branch only; nothing reads them unless a separate job or a person looks.