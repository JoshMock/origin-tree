---
name: origin-tree-weekly-source-discovery
description: Run the weekly source-discovery job for Origin Tree. Finds NEW genealogical/historical record sources, verifies them, writes manifests, and pushes a discovery branch. Use when you want to run a discovery cycle manually.
---
# Origin Tree Weekly Source Discovery

This skill runs a full source-discovery cycle: finds new sources, writes manifests, runs guardrails, and pushes a branch.

## When to use

- Manual discovery run (the scheduled job runs every Monday 9am)
- Testing the discovery workflow
- Adding sources from a specific search session

## Inputs

- Repo: `/opt/data/home/Code/origin-tree`
- Existing manifests: `sources/**/*.yaml`
- Budget: hard cap of 60 web fetches and 45 minutes

## Procedure

1. **Read existing catalog**
   - Read `sources/**/*.yaml` to learn manifest format and collect existing ids/hostnames
   - Read `README.md` and `docs/index.md` (they state no counts on purpose)
   - Review previous run's digest for continuity (reject re-proposals)

2. **Search for new sources**
   - Search for: state/national archives, genealogical societies, cemetery/burial indexes, newspaper collections, census/vital-record indexes, court/land records, immigration/naturalization indexes, local heritage sites with downloadable data
   - Prefer machine-readable or clearly addressable record endpoints
   - Use seed hubs (archive aggregators, society directories)

3. **Judge each promising source**
   - Does it actually hold records (not just a description/research guide)?
   - Is there an addressable URL per record or a search endpoint?
   - Is there a stated licence or terms page?
   - Reject: pages that only describe holdings, hosts/ids already in catalog

4. **Probe accepted URLs**
   - Write manifest, then `uv run genealogy probe` or direct HEAD/GET
   - Tier-2 rule: 404/410/5xx/transport errors = dead; 401/403/429 = gated but alive
   - Dead sources are still worth cataloguing — write manifest, let probe record failed verdict

5. **Write manifests**
   - Location: `sources/<country>/<kind>/<id>.yaml`
   - Format: follow existing manifests exactly
   - Filename uses hyphens; manifest `id` uses underscores (e.g., `land-roll.yaml` → `id: land_roll`)
   - `acquisition.urls`: list of mappings, each `- url: <http(s) URL>` + `type: <api|query_endpoint|download|landing_page>`
   - At most ONE queryable URL (`api` or `query_endpoint`)
   - `licence.status` MUST be `needs-check` (never `open`/`restricted` — human decides)
   - `licence.url` = page actually fetched
   - `licence.note` = short quoted excerpt OR explicit sentence naming absence of one
   - If can't fetch licence page, drop the source rather than guessing

6. **Run guardrails**
   - `uv run python scripts/checks.py --full` and fast checks
   - Fix anything flagged (manifest schema, licence-evidence, README/CLI drift)
   - Do not commit while a guardrail is red

7. **Commit and push**
   - Branch: `discovery/<ISO-week>` (e.g., `discovery/2026-W49`)
   - Commit message ends with `Review-owed: Gate 2` (NOT `Reviewed-by: none`)
   - Push to origin

## Output

A one-screen digest in three sections:
- NEW (id, what it holds, licence status, probe verdict)
- FAILED SINCE LAST WEEK (sources that now demote)
- STILL ALIVE
Plus: manifests added, branch name, rejections and why

## Notes

- The scheduled job loads the `genealogy-data-project` skill and runs with `web` + `terminal` toolsets from `/opt/data/home/Code/origin-tree`
- `gh` is authenticated as `joshmock-bot`
- If a PR already exists for the branch, you may comment on it, but opening the PR remains a human step