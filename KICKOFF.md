# KICKOFF — jobscouter

## Goal
A daily GitHub Action that pulls job postings from public job board APIs, filters them with the user's own rules, and opens one GitHub Issue in the user's private repo with the new matches.

It replaces this manual loop: search, drop postings with no salary, drop client-facing sales roles, then review the rest one by one.

## How people use it
1. Click **Use this template** on the public repo. Choose **Private**.
2. Edit `config/filters.yml` and `config/watchlist.yml` in their copy.
3. Optional: turn on the AI pass in `filters.yml`. By default it uses GitHub Models with the built-in `GITHUB_TOKEN`, so no key is needed. To use another provider, set `ai_pass.provider` and add that provider's key as a repository secret.
4. Each morning the Action runs and opens an Issue. GitHub notifies the repo owner.

The tool never asks for a name or email. It uses the built-in `GITHUB_TOKEN` and the repo owner from `GITHUB_REPOSITORY`. GitHub handles notifications.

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

## Config (user-owned, lives in the private repo)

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
  provider: github-models     # github-models (no key) | anthropic | gemini | openai-compatible
  model: openai/gpt-4o-mini   # example; check the provider's current catalog
  base_url: null              # only for openai-compatible (Groq, OpenRouter, Mistral, etc.)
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

## State (in the private repo)
- `state/seen.json` — posting IDs already shown.
- `state/decisions.json` — `applied` or `skipped`, set by the user.
- The user marks decisions by checking boxes in the Issue. Next run reads the checked boxes and writes them to `decisions.json`, then closes the old Issue.
- The Action commits state back with the `GITHUB_TOKEN`. Never overwrite a decision the user made.

## Outputs
- One Issue per run, titled `jobscouter: N new (YYYY-MM-DD)`, assigned to the repo owner.
- Each item: title, company, pay range, location, source, link, and two checkboxes: applied, skip.
- No Issue when there are zero new matches.
- `results/latest.csv` with the same rows.

## Repo basics
- Python 3.12, `pytest`, `responses`, `pyyaml`. `httpx` or `requests` (pick one, write an ADR).
- `.github/workflows/daily.yml` (schedule plus manual run) and `.github/workflows/ci.yml` (tests and lint).
- `.env.example` with `ANTHROPIC_API_KEY=`, `GEMINI_API_KEY=`, `OPENAI_COMPATIBLE_API_KEY=`. All optional.
- `daily.yml` asks for `permissions: models: read` so GitHub Models works with `GITHUB_TOKEN`.
- AI calls go through one small `Classifier` interface. One adapter per provider. Free tiers have tight rate limits, so batch postings and back off on 429.
- README with a Mermaid "How it works" diagram and a setup section for template users.
- Note in README: private repos use the account's monthly Actions minutes. One daily run is small.

## Out of scope
- LinkedIn and Indeed. No job-seeker API, and scraping breaks their terms.
- Applying, messaging, or filling forms.
- Storing anyone's data in the public template.

## Steps (stop for review after each)
1. Scaffold: repo layout, `Posting` dataclass, config loader with schema checks, CI. Tests for the loader.
2. Greenhouse source plus fixtures and tests.
3. Filters 1–5 plus tests.
4. State files and the Issue digest (read checked boxes, write decisions). Tests with a fake GitHub API.
5. Daily workflow. One manual run on a test private repo.
6. Lever, then Ashby. Same pattern.
7. AI pass behind the flag. GitHub Models adapter first, then Anthropic, then generic OpenAI-compatible. Tests with a fake API.
8. Cargo. Probe first; write an ADR on what you found.
9. Workday last, behind a flag, with an ADR on its limits.
10. README, diagram, ADR index.
