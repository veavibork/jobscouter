# Build history: the project brief

This is the brief the project was built from, one step at a time. The [README](../README.md) and the [decision records](adr/README.md) hold the current facts.

## Goal
A local command that pulls job postings from public job board APIs, filters them with the user's own rules, and adds new matches to a page in the browser for review. The user starts each run by hand (ADR 0012).

It replaces this manual loop: search, drop postings with no salary, drop client-facing sales roles, then review the rest one by one.

## How people use it
1. Clone or download the public repo.
2. Put their own `filters.yml` and `watchlist.yml` in the personal folder. `python -m jobscouter find "Company"` looks up board names for the watchlist (ADR 0016). `python -m jobscouter add-link <job links>` adds the boards behind saved job links to the watchlist, and `python -m jobscouter scout` shows what each watched board would give. `boards.csv` lists boards the user ruled out (ADR 0019). With `kaggle: true` in the watchlist, each run also adds new boards found in a public Kaggle dataset of job listings (ADR 0020). Git ignores that folder, so personal data never gets pushed.
3. Optional: mark postings `review me` and run `python -m jobscouter review` to get Claude's label on just those. An optional `profile.md` in the personal folder tells Claude who they are and how they judge a posting (ADR 0014). It runs the user's own installed Claude Code (`claude -p`), signed in with their own account. No key is needed.
4. Run the command whenever they want new matches, then review them with `python -m jobscouter view`, a page in their browser (ADR 0015). The page also has "Get jobs" and "Review jobs" buttons, so the terminal is only needed to start it.

The tool never asks for a name, email or token.

## Sources (build in this order)
All are keyless and per company, so the user keeps a watchlist of company slugs.

| Order | Source | Endpoint | Pay field |
|---|---|---|---|
| 1 | Greenhouse | `GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true&pay_transparency=true` | `pay_input_ranges` (min_cents, max_cents, currency_type) |
| 2 | Lever | `GET https://api.lever.co/v0/postings/{slug}?mode=json` (EU: `api.eu.lever.co`) | `salaryRange` {min, max, currency, interval} |
| 3 | Ashby | `GET https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true` | compensation tiers |
| 4 | Cargo | `GET https://www.getcargo.ai/jobs` (GTM roles only); a source of new boards, not of postings (ADR 0024) | not used |
| 5 | Workday | `POST https://{company}.wd{N}.myworkdayjobs.com/wday/cxs/{company}/{site}/jobs`, then one `GET` per wanted job (ADR 0021) | in the description only |
| 6 | SmartRecruiters | `GET https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100&offset={n}`, then one `GET` per wanted job (ADR 0022) | in the description only |
| 7 | Rippling | `GET https://ats.rippling.com/api/v2/board/{board}/jobs?page={n}&pageSize=100`, then one `GET https://api.rippling.com/platform/api/ats/v1/board/{board}/jobs/{id}` per wanted job (ADR 0023) | `payRangeDetails`, when set |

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
  model: haiku                # null uses Claude Code's default
  question: "Based on the profile, should this person apply?"
```

`config/watchlist.yml` — example slugs only.

```yaml
greenhouse: [example-co]
lever: [example-co]
ashby: [example-co]
cargo: false
workday: []
smartrecruiters: []
rippling: []
```

## Filter order
1. Drop anything already in the decisions file (ADR 0013).
2. Salary rule. Normalize hourly or monthly to annual. Missing pay → drop if `require_listed`.
3. Location rule, then the hybrid and in-office check when `remote_only` is on (ADR 0017).
4. Title include and exclude.
5. Description exclude.
6. AI pass, only if `ai_pass.enabled` and only on what survives steps 1–5. Off by default; the usual way is `review` on postings the user picks (ADR 0014). Its answer is a label with a one-line reason. It never drops a posting.

## State and outputs (in the personal folder)
- `state/postings.db`: every fetched posting, with first seen, last seen and gone dates (ADR 0013).
- `decisions.csv`: one row per posting shown. The user edits its `action` column: open, review me, reviewed, will apply, have applied, interviewing, was rejected, skipped and closed. A run only appends rows; the viewer changes an action when the user picks one (ADRs 0013, 0015).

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
4. State files (ADR 0006). Done.
5. Run order and run summary (ADR 0006). Done.
6. Lever, then Ashby. Done.
7. Go local (ADR 0012), in small PRs:
   1. Docs: ADR 0012, CLAUDE.md, KICKOFF. Done.
   2. Delete the GitHub code. Add the git-ignored personal folder. The run writes only local files. Done.
   3. The postings store and the decisions file (ADR 0013). Done.
   4. AI pass through `claude -p`, behind the flag (ADR 0014). Done.
   5. The viewer (ADR 0015), and the `review` command for postings the user marks `review me` (ADR 0014). Done.
8. Cargo, as a source of new boards (ADR 0024). Done.
9. Workday, with an ADR on its limits (ADR 0021). Done.
   - SmartRecruiters (ADR 0022). Done.
   - Rippling (ADR 0023). Done.
10. README and diagram. The ADR index is done (`docs/adr/README.md`).
