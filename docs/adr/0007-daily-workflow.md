# 0007. Daily workflow and run order

Date: 2026-12-07
Status: Superseded by ADR 0012 (local-only, manual runs).

## Context
KICKOFF step 5: a scheduled GitHub Action that runs the whole cycle in the user's private repo and commits state back.

## Decisions

### Run order (`python -m jobscouter run`)
1. Load and validate config. Setup errors exit with code 2.
2. Check the repo (one API call):
   - **Template repo: do nothing, exit 0.** The public template has the same workflow and must not run itself.
   - **Public repo: refuse, exit 2**, unless the repository variable `JOBSCOUTER_ALLOW_PUBLIC` is `true`. Results and decisions would otherwise be public.
3. Load state. A broken state file exits 2 (ADR 0006).
4. Fetch every board. One failing board is reported and skipped. **If every board fails, exit 1 before touching Issues or state**, so the user never sees a false "0 new".
5. Record ticks from previous digests, filter, publish today's Issue, save state, close old digests. Saving state comes before closing, and ADR 0006's recovery covers a failed commit.
6. Write a run summary to the Actions job summary (`GITHUB_STEP_SUMMARY`): boards ok/failed, matches, drops by rule, unsupported sources.

`--dry-run` prints the digest and changes nothing, for local testing.

### Workflow (`.github/workflows/daily.yml`)
- Triggers: daily at 12:17 UTC, plus a manual "Run workflow" button. An off-the-hour minute avoids GitHub's busiest scheduling times.
- Permissions: `contents: write` (commit state) and `issues: write` (digest). Nothing else.
- `concurrency` stops two runs overlapping.
- State is committed with `if: always()`, so a run that fails after saving state still keeps it. The commit step pulls with rebase before pushing, in case the user edited config during the run.

### `models: read` removed
KICKOFF asked for `permissions: models: read` so the AI pass could use GitHub Models with the built-in token. **GitHub Models was fully retired on July 30, 2026** (GitHub changelog, 2026-07-01). The permission would grant access to nothing, so it is left out. The AI pass needs a new default provider; that is decided in step 7.

## Consequences
- The template repo runs the workflow on schedule but exits immediately. This uses a few seconds of free public-repo Actions time.
- Sources not built yet (Lever, Ashby, Cargo, Workday) are listed as skipped in the run summary, not treated as errors.
