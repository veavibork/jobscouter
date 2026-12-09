# 0022. SmartRecruiters as a source

Date: 2026-12-08
Status: Accepted

## Context
- SmartRecruiters hosts company job pages at `https://jobs.smartrecruiters.com/<Company>/<id>-<title>` and `https://careers.smartrecruiters.com/<Company>`.
- Its Posting API needs no key. Probes on 2026-12-08:
  - `GET https://api.smartrecruiters.com/v1/companies/<Company>/postings?limit=N&offset=N` returns `totalFound` and `content`. Each job has `id` (digits), `name`, `releasedDate`, and `location` with `fullLocation`, `country` (lowercase two letters), `remote` and `hybrid`. A limit of 100 is accepted.
  - `GET .../postings/<id>` returns `postingUrl` (the public page) and `jobAd.sections`: `jobDescription`, `qualifications`, `additionalInformation` and `companyDescription`, each with a `title` and HTML `text`. There is no structured pay.
  - An unknown company returns 200 with `totalFound: 0`, not 404. Company names don't depend on case (`Mirantis`, `mirantis` and `MIRANTIS` return the same jobs). An unknown job returns 404.
- Terms:
  - SmartRecruiters' developer docs describe the Posting API as a way for its customers to build career sites. Their examples call it without a key. They state no rate limit.
  - No API terms were found. The candidate Terms of Use ban "automatic means to access content or data from other users"; they don't name the API.
  - `api.smartrecruiters.com/robots.txt` allows only `LinkedInBot` and disallows everything for other agents.
  - The user accepted this for personal, read-only use, with as few requests as the source allows.

## Decisions
- SmartRecruiters is off by default, because its `robots.txt` asks all crawlers except LinkedIn's to stay out of the API. Each user decides for themselves: `use_smartrecruiters: true` in `watchlist.yml` turns it on.
  - When it's off, `run` and `scout` skip any `smartrecruiters:` boards and say how many, with how to turn them on.
  - When it's off, `add-link`, the Kaggle step (ADR 0020) and the Cargo step (ADR 0024) don't add SmartRecruiters boards. Their links are reported as turned off.
- A SmartRecruiters board is the company name from its links, for example `Acme`, under `smartrecruiters:` in `watchlist.yml` and in `boards.csv`. It uses the same name rules as Greenhouse, Lever and Ashby.
- Fetching a board:
  - List pages of 100 until `totalFound` is reached or a page comes back empty; at most 100 pages (10,000 jobs).
  - A wanted check decides which jobs get details: the title passes the title filters, and the list location isn't clearly outside the user's countries. Other jobs are kept with list data only (title, location, link, no description), so the store still sees them and marks them gone when they leave.
  - A wanted job already in the postings store with a description reuses the stored copy. Otherwise its details are fetched. A job whose details fail is kept with list data and logged.
  - Requests go one at a time and use the shared retry (ADR 0006).
- Mapping to `Posting`:
  - `source_id` is the job `id`, and `company` is the board name.
  - `location` is `fullLocation`, or city, region and country joined.
  - `remote` is the list's `remote` flag.
  - `country` is the list's country code, uppercased.
  - `posted` is the UTC date of `releasedDate`.
  - The link is `postingUrl` when it is on `jobs.smartrecruiters.com`, otherwise `jobs.smartrecruiters.com/<Company>/<id>`.
  - The description is the four sections in the order above, each under its title. Pay comes from the description through the existing pay-from-text step.
- `add-link` accepts `jobs.smartrecruiters.com/<Company>/...` and `careers.smartrecruiters.com/<Company>` links. It checks the board with one list request of one job. A board with 0 jobs is not added, because SmartRecruiters can't tell an empty board from a wrong company name.
- `scout` uses the same wanted check. `find` doesn't guess SmartRecruiters names, for the same reason.
- The Kaggle step (ADR 0020) also reads SmartRecruiters links.

## Consequences
- A wrong company name in `watchlist.yml` gives 0 jobs on every run, with no error.
- The first run on a large board costs one request per 100 jobs plus one per wanted job. Later runs cost the list pages plus details for new wanted jobs.
- If SmartRecruiters changes this API or blocks the tool, the board fails and is listed under failed boards; other boards are unaffected.
