# 0021. Workday as a source

Date: 2026-12-08
Status: Accepted

## Context
- Workday hosts each company's career site at `https://<company>.wd<N>.myworkdayjobs.com/<site>`. The Kaggle job-listings file (ADR 0020) had 219 open remote US jobs passing the user's title filters on Workday, from 133 companies. That is about as many as Greenhouse, and more than any other missing system.
- The career pages load their data from JSON at `/wday/cxs/<company>/<site>/...`. Probes on 2026-12-08 (Parexel, iRhythm):
  - `POST .../jobs` with `{"appliedFacets": {}, "limit": 20, "offset": N, "searchText": ""}` returns `total` and up to 20 `jobPostings`: `title`, `externalPath`, `locationsText` (a place, `Remote - US`, or "`N` Locations"), `postedOn` ("Posted 4 Days Ago", "Posted 30+ Days Ago") and `bulletFields`. A limit over 20 is refused (400). Only the first page has the real `total`; later pages say 0.
  - `GET .../job/<path>` returns one job: `jobDescription` (HTML), `location`, `startDate` (the posted date), `jobReqId`, and `jobRequisitionLocation.country.alpha2Code`. Pay is only in the description text.
  - An unknown site returns 404; an unknown company returns 422; a removed job returns 404.
- It is not a documented API. The company's `robots.txt` allows its career site and doesn't list `/wday/cxs/`. Workday's own Online Terms of Service ban scraping on workday.com and on pages that reference those terms; the career pages link only to the employer's privacy policy. The user accepted this for personal, read-only use.
- A big company can list thousands of jobs, and each description is a separate request.

## Decisions
- A Workday board is written `<company>.wd<N>/<site>`, for example `acme.wd5/External_Careers`, in `watchlist.yml` under `workday:` and in `boards.csv`. The company is lowercase letters, digits and hyphens; the site is letters, digits, `_` and `-`.
- Fetching a board:
  - List pages, 20 at a time, until the first page's `total` is reached or a page comes back empty; at most 250 pages (5,000 jobs).
  - Before asking for a job's details, the run asks whether the job is wanted: its title passes the title filters, and its list location isn't clearly outside the user's countries. Jobs that aren't wanted are kept with list data only (title, location, link, no description), so the store still sees them and marks them gone when they leave.
  - A wanted job already in the postings store with a description reuses the stored copy. Otherwise its details are fetched. A job whose details fail is kept with list data and logged.
  - Requests go one at a time, at least 1 second apart across all Workday boards. They use the shared retry (ADR 0006) with waits of 30 then 60 seconds. A 404 or 422 on the first list page means the board doesn't exist.
  - A 429 on a job's details stops the board, like a 429 on the list.
  - A bot check stops all Workday boards for the run at once, with no retries. The run summary says "N boards skipped after a bot check". Any answer with the header `Cf-Mitigated: challenge` counts, whatever its status. Retrying a challenge can't succeed and only adds to the pressure.
- **Identity:** requests say `User-Agent: jobscouter`. A user can set `workday_user_agent:` in their own `watchlist.yml` to send a different one to Workday only; `run`, `scout` and `add-link` use it. The setting takes printable ASCII, 1 to 300 characters. The template's example config leaves it unset, so no one sends another identity without choosing to.
- Mapping to `Posting`: `source_id` is `<company>.<last part of the job path>` (cut to fit 128 characters); the link is the job's public page; `company` is the Workday company name; `remote` is true when the remote type says "remote" or the location says "remote", "work at home" or "work from home", otherwise unknown; `country` comes from the details; `posted` is `startDate`, or for list-only jobs the relative date counted back from today ("30+ Days Ago" gives no date). Pay comes from the description through the existing pay-from-text step.
- `add-link` accepts Workday links (`<company>.wd<N>.myworkdayjobs.com/[<locale>/]<site>/...` and `wd<N>.myworkdaysite.com/recruiting/<company>/<site>/...`). It checks the board with one list request instead of a full fetch.
- `scout` fetches Workday boards with the same wanted check.
- The Kaggle step (ADR 0020) also reads Workday links, so new Workday boards are found the same way as the others.

## Consequences
- On 2026-12-08, a run over 132 Workday boards with no pause between requests got HTTP 429 from Workday's Cloudflare layer on almost every board. The 1-second pacing is a first guess, to be checked against real runs; it makes a full first run over many boards slower.
- Later that day, probes showed the 429 was a Cloudflare bot check, not a rate limit: one list request answered HTTP 429 in 0.1 seconds with `Cf-Mitigated: challenge`, an HTML challenge page, and no `Retry-After` (saved as `tests/fixtures/workday/challenge.json`).
  - It keyed on the User-Agent, not the IP. A browser opened Workday job pages from the same IP. The same request with a Chrome User-Agent got HTTP 200 and JSON. `Mozilla/5.0 (compatible; jobscouter)` was still challenged.
  - The user chose to set a Chrome User-Agent for Workday in their own config, for a personal, read-only, paced search. If Workday challenges that too, the run stops Workday at once rather than pushing on, since an IP-wide block would also stop the user's browser from applying through Workday.
- The first run on a large Workday board costs one request per 20 jobs plus one per wanted job. Later runs cost the list pages plus details for new wanted jobs.
- A posting whose title or location filters change later gets its details on the next run, since the stored copy has no description.
- Workday postings with pay only in a format the pay reader doesn't know are dropped by the salary rule when `require_listed` is on.
- If Workday changes this JSON, the board fails and is listed under failed boards; other boards are unaffected.
