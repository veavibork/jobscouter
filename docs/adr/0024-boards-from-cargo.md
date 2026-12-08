# 0024. New boards from Cargo's GTM engineer job board

Date: 2026-12-08
Status: Accepted

## Context
- Cargo runs a job board for GTM engineering roles at `https://www.getcargo.ai/jobs`. On 2026-12-08 it listed 1,664 open roles, "verified weekly", from 4,583 offers posted since 2026-04-17.
- There is no API. The page is one request of about 1.2 MB:
  - A schema.org `Dataset` block gives the board's update date (`dateModified`).
  - The rows are embedded in the page's Next.js data as a `{"jobs":[...]}` array. Each row has `companyName`, `companyDomain`, `jobTitle`, `jobDescription` (one line), `jobLocation` (`remote`, `hybrid` or `onSite`), `jobUrl`, `seniority`, `datePosted`, `country` (a name), and sometimes `payRange` (loose text).
  - `/jobs.md` lists only the 50 newest roles.
- About 45% of the links point to LinkedIn, Indeed or a company's own careers page, not to a job board.
- Terms:
  - `robots.txt` allows all agents and states `ai-input=yes`.
  - The terms of service cover Cargo's paid product and say nothing about reading the site.
- 183 rows passed the user's filters on 2026-12-08. They gave 79 boards: 72 from their links and 7 from the company name or domain. 52 boards were new.

## Decisions
- Cargo is a discovery step, like Kaggle (ADR 0020), turned on with `cargo: true` in `watchlist.yml`. It is skipped in a dry run.
- Each run reads the page. If its update date is the one last processed, nothing else happens.
- Otherwise, rows that pass the title filters and the location filter (`remote_only` against `jobLocation`; `countries` against the country name) are placed, skipping job links seen in an earlier update:
  - A job board link gives its board.
  - LinkedIn, Indeed, company careers pages and embedded links:
    - The company name and domain, plus the site for embedded links, are turned into board names with the `find` guesses. These are tried on Greenhouse, Lever and Ashby.
    - A board counts only if it has a job with the same title (one title containing the other, ignoring case), or, for embedded links, the same job id.
    - Ruled-out boards are not tried. Each board is fetched at most once per run.
  - Links to other systems are not placed.
- New boards are live-checked and added as in ADR 0020.
- Jobs that can't be placed go to `cargo_unplaced.csv` in the personal folder:
  - Columns: `found`, `company`, `domain`, `title`, `link`, `reason`.
  - Rows are only added, never changed or removed. A link already in the file is not added again.
  - Text that a spreadsheet would read as a formula is escaped.
- `state/cargo.json` keeps the last update date and every job link processed. It is saved only after the watchlist and the file are written.
- The run report shows one Cargo line and lists the boards added.
- Cargo rows are never postings themselves. Their descriptions are one line, and their pay is loose text.

## Consequences
- The first processing of an update costs one page request, plus up to three requests per guessed board name. On 2026-12-08 that was about 2.5 minutes. Later updates cost only the new rows.
- A guessed board whose job title was reworded, or whose job has closed, isn't added; the job is listed in the file with the boards that were tried.
- If Cargo changes its page, the step reports a problem and the run carries on with the boards already watched.
