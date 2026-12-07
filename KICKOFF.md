# KICKOFF — jobscouter

## Goal
A local command that pulls job postings from public job board APIs, filters them with the user's own rules, and writes a digest of new matches. The user starts each run by hand (ADR 0012).

It replaces this manual loop: search, drop postings with no salary, drop client-facing sales roles, then review the rest one by one.

## How people use it
1. Clone or download the public repo.
2. Put their own `filters.yml` and `watchlist.yml` in the personal folder. Git ignores that folder, so personal data never gets pushed.
3. Optional: turn on the AI pass in `filters.yml`. It runs the user's own installed Claude Code (`claude -p`), signed in with their own account. No key is needed.
4. Run the command whenever they want new matches. Later, the HTML page (issue #9) gets a "run now" button.

The tool never asks for a name, email or token.

## Sources (build in this order)
All are keyless and per company, so the user keeps a watchlist of company slugs.

| Order | Source | Endpoint | Pay field |
|---|---|---|---|
| 1 | Greenhouse | `GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true&pay_transparency=true` | `pay_input_ranges` (min_cents, max_cents, currency_type) |
| 2 | Lever | `GET https://api.lever.co/v0/postings/{slug}?mode=json` (EU: `api.eu.lever.co`) | `salaryRange` {min, max, currency, interval} |
| 3 | Ashby | `GET https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true` | compensation tiers |
| 4 | Cargo | getcargo.ai/jobs (GTM roles only) | in page; probe first |
| 5 | Workday | per-tenant hidden JSON; no public API | fragile; build last, behind a flag |

Probe each endpoint live once before coding it. Save the response as a fixture. If a field is not where this table says, stop and report it.

## Config (user-owned, lives in the personal folder)

`config/filters.yml` — the template ships this neutral example. It narrows results but reflects no real person.

```yaml
salary:
  require_listed: true        # drop postings with no pay range
  currency: USD
  min_annual: 100000          # drop if the top of the range is below this
location:
  remote_only: true
  countries: [US]
titles:
  include_any: [analyst, engineer, operations]
  exclude_any: [intern, sales, account executive, account manager, recruiter]
description:
  exclude_any: [security clearance, ts/sci, relocation required]
ai_pass:
  enabled: false
  provider: claude-code       # the user's own Claude Code login; an API key adapter may come later
  model: null                 # null uses Claude Code's default
  question: "Is this a client-facing sales or account role?"
digest:
  max_items: 50
```

`config/watchlist.yml` — example slugs only.

```yaml
greenhouse: [example-co]
lever: [example-co]
ashby: [example-co]
cargo: true
workday: []
```

## Filter order
1. Drop anything already in state (seen, skipped, or applied).
2. Salary rule. Normalize hourly or monthly to annual. Missing pay → drop if `require_listed`.
3. Location rule.
4. Title include and exclude.
5. Description exclude.
6. AI pass, only if enabled and only on what survives steps 1–5. Its answer is a label with a one-line reason. It never drops on its own; it moves a posting to a "probably skip" section of the digest.

## State and outputs (in the personal folder)
- `seen.json`: postings already shown, with first seen, last seen and posted dates.
- A decisions file the user edits. Its `action` column takes: open, will apply, have applied, interviewing, was rejected, skipped and closed. The next run reads it. A value the user set by hand is never overwritten without a flag.
- A readable digest of new matches for each run. Nothing is written when there are zero new matches.
- `results/latest.csv` with the same rows.

## Repo basics
- Python 3.12, `pytest`, `responses`, `pyyaml`, `requests` (ADR 0002).
- `.github/workflows/ci.yml` tests and lints pull requests. There is no run workflow (ADR 0012).
- The AI pass calls Claude Code as a subprocess, with its tools turned off and a JSON schema for the answer. Tests fake the subprocess.
- README with a Mermaid "How it works" diagram and a setup section.

## Out of scope
- LinkedIn and Indeed. No job-seeker API, and scraping breaks their terms.
- Applying, messaging, or filling forms.
- Storing anyone's data in the public template.

## Steps (stop for review after each)
1. Scaffold: repo layout, `Posting` dataclass, config loader with schema checks, CI. Tests for the loader. Done.
2. Greenhouse source plus fixtures and tests. Done.
3. Filters 1–5 plus tests. Done.
4. State files and the Issue digest. Done, then replaced by ADR 0012.
5. Daily workflow. Done, then replaced by ADR 0012.
6. Lever, then Ashby. Done.
7. Go local (ADR 0012), in small PRs:
   1. Docs: ADR 0012, CLAUDE.md, KICKOFF.
   2. Delete the GitHub code. Add the git-ignored personal folder. The run writes only local files.
   3. The decisions file with the `action` column.
   4. AI pass through `claude -p`, behind the flag. Tests with a fake subprocess.
8. Cargo. Probe first; write an ADR on what you found.
9. Workday last, behind a flag, with an ADR on its limits.
10. README, diagram, ADR index.
