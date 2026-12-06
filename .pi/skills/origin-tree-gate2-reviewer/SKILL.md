---
name: origin-tree-gate2-reviewer
description: Gate 2 reviewer for Origin Tree's weekly source-discovery run. Reviews the discovery branch, applies fixes, and attests with a Reviewed-by trailer. Use after a discovery run pushes a branch.
---
# Origin Tree Gate 2 Reviewer

This skill performs the judgement gate (Gate 2) for a source-discovery run. The reviewer did NOT write the changes.

## When to use

- After the weekly discovery job pushes a `discovery/<ISO-week>` branch
- Manual review of a discovery branch

## Inputs

- Repo: `/opt/data/home/Code/origin-tree`
- Discovery run's digest (injected as context)
- Branch: `origin/discovery/<ISO-week>` matching the digest

## Procedure

1. **Find the branch**
   ```bash
   git fetch origin
   git branch -r --list 'origin/discovery/*'
   ```
   Pick the branch matching the ISO week in the digest. If none exists or digest says nothing added, report and stop.

2. **Diff against main**
   ```bash
   git diff main...origin/discovery/<week> -- sources/
   ```

3. **Requirements check** (per AGENTS.md)
   - Each added manifest does what the discovery prompt asked
   - Verify: `id` equals filename (hyphens in file, underscores in id); `id/title/kind/provider` present; `acquisition.method` and `urls` present; every URL entry is a mapping with type from closed set (`api`, `query_endpoint`, `download`, `landing_page`); at most one queryable URL; no URL template
   - `licence.status` is `needs-check` for new entries; `licence.note` quotes excerpt or states no licence published
   - Reject manifests that only describe holdings or reuse id/host already catalogued
   - Cite file and line for each finding

4. **Advisory trope findings**
   - Run `uv run python scripts/checks.py` and deal with each trope finding

5. **Cleanup pass**
   - Correctness: claim traces to source record; licence sentence was fetched; URL typed honestly
   - Consistency with surrounding manifests (naming, layering)
   - Apply AGENTS.md conventions
   - No new dependency without clear justification

6. **Over-engineering pass**
   - One line per finding: `<file>:L<line>: <tag> <what to cut>. <what replaces it>.`
   - Tags: `delete:` dead code/speculative feature; `stdlib:` hand-rolled thing stdlib ships; `native:` code doing what platform already does; `yagni:` abstraction with one implementation; `shrink:` same logic, fewer lines
   - End with `net: -<N> lines possible` or `Lean already. Ship.`

7. **Apply fixes**
   - Edit files directly
   - Re-run `uv run python scripts/checks.py --full`; must pass

8. **Commit and push**
   - Commit to the same discovery branch with trailer:
     ```
     Reviewed-by: <your model name> (chained Gate 2 review job)
     ```
   - Push to origin
   - Never merge to main, never open PR yourself

## Output

- What you changed and why (bulleted)
- What you left alone
- What needs a human decision (licence calls, thresholds, anything customer-facing)
- Branch name and whether a PR exists

## Notes

- The scheduled job runs Monday 10:15am, chained after the discovery job (`context_from` the discovery job id)
- Loads `genealogy-data-project` skill with `web` + `terminal` toolsets
- Delivers to the Matrix room