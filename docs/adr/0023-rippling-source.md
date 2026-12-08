# 0023. Rippling as a source

Date: 2026-12-08
Status: Accepted

## Context
- Rippling hosts job boards at `https://ats.rippling.com/<board>/jobs`, with jobs at `.../jobs/<uuid>`. Some boards redirect to the company's own careers site.
- Probes on 2026-12-08 (seven boards):
  - The board page loads `GET https://ats.rippling.com/api/v2/board/<board>/jobs?page=N&pageSize=N`. It returns `items`, `page`, `pageSize`, `totalItems` and `totalPages`. A page size of 1,000 was accepted.
  - Each item has `id` (a UUID), `name`, `url`, `department` and `locations`. Each location has `name`, `countryCode` and `workplaceType` (`REMOTE`, `ON_SITE` or `HYBRID`). There is no date.
  - A job with several places is listed once per place, with the same `id`. `totalItems` counts the repeats.
  - `GET https://api.rippling.com/platform/api/ats/v1/board/<board>/jobs/<uuid>` returns the same object the public job page embeds: `description.role` and `description.company` (HTML), `workLocations`, `createdOn`, and `payRangeDetails` (`currency`, `frequency` such as `YEAR` or `HOUR`, `rangeStart`, `rangeEnd`, `location`). 1 of 12 sampled jobs had pay ranges.
  - An unknown board returns 404 on both hosts. Board names depend on case (`erepublic` works; `eRepublic` returns 404).
- Terms:
  - `ats.rippling.com/robots.txt` disallows only `/internal/`. `api.rippling.com` has no robots file.
  - Neither endpoint appears in Rippling's public developer docs, which describe `api.rippling.com` as the older API.
  - No terms page that could be read mentions automated access to public job boards.

## Decisions
- A Rippling board is the name from its links, for example `acme` from `ats.rippling.com/acme/jobs`, under `rippling:` in `watchlist.yml` and in `boards.csv`. It is fetched with the case it was saved with and compared without case, as with Lever.
- Fetching a board:
  - List pages of 100 until `totalPages` is reached or a page comes back empty; at most 100 pages.
  - Rows with the same `id` become one job with all their places.
  - The wanted check from ADR 0021 decides which jobs get details. Other jobs are kept with list data only.
  - A wanted job already in the postings store with a description reuses the stored copy. Otherwise its details are fetched. A job whose details fail is kept with list data and logged.
  - Requests go one at a time and use the shared retry (ADR 0006). A 404 on the list means the board doesn't exist.
- Mapping to `Posting`:
  - `source_id` is the job's UUID, and `company` is the board name.
  - `location` is the place names joined with "; ".
  - `remote` is true when any place is `REMOTE`, false when every place is `ON_SITE` or `HYBRID`, and otherwise unknown.
  - `country` is set only when every place has the same `countryCode`.
  - `posted` is the UTC date of `createdOn`; list-only jobs have no date.
  - The link is `ats.rippling.com/<board>/jobs/<uuid>`.
  - The description is the role text, then the company text.
  - Pay comes from `payRangeDetails`, labeled with its location. Ranges with an unknown frequency or a missing currency are skipped and logged. Jobs without ranges go through the existing pay-from-text step.
- `add-link` accepts `ats.rippling.com/[<locale>/]<board>/jobs[/<uuid>]` links. It checks the board with one list request of one job.
- `scout` uses the same wanted check. `find` doesn't guess Rippling names.
- The Kaggle step (ADR 0020) also reads Rippling links.

## Consequences
- The first run on a board costs one request per 100 list rows plus one per wanted job. Later runs cost the list pages plus details for new wanted jobs.
- If Rippling retires the older API host, details fail. Jobs keep list data, and the failures are logged.
- If Rippling changes either endpoint, the board fails and is listed under failed boards; other boards are unaffected.
