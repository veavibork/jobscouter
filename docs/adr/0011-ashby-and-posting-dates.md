# 0011. Ashby source, posting dates, and last-seen tracking

Date: 2026-12-07
Status: Accepted

## Context
KICKOFF step 6, part 3: Ashby. Its public endpoint is `GET https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true`. We probed six live boards (openai, crusoe, clera, fluidstack, leland, talkiatry; 2,052 postings).

What we found:
- The response is `{"apiVersion": "1", "jobs": [...]}`. A missing board returns HTTP 404 with the body `Not Found`.
- Pay is in `compensation.compensationTiers[]`. Each tier has a `title` (for example "Zone A" or "San Francisco, Seattle or New York") and `components[]`. A component has `compensationType` (Salary, EquityCashValue, EquityPercentage, Commission, Bonus), `interval` ("1 YEAR", "1 HOUR", or "NONE" for equity percentage), `currencyCode`, `minValue` and `maxValue`.
- 1,222 postings had salary tiers, and none had junk values. `summaryComponents` never had salary that the tiers lacked.
- `shouldDisplayCompensationOnJobPostings: false` never came with salary data.
- Postings can disagree with themselves: one had `workplaceType: Hybrid` and `isRemote: true`.
- `address.postalAddress.addressCountry` is a country name ("United States", "USA", "US", "Germany"). pycountry resolved every name we saw.
- There is no company name field.
- Every posting has `publishedAt`.
- The user asked to start keeping posting dates (for a future recency filter) and the last day each posting was seen (to spot postings that were taken down). Greenhouse has `first_published`, Lever has `createdAt` (milliseconds since 1970), and Ashby has `publishedAt`.

## Decisions
### Ashby
- **Pay:** only `Salary` components. Equity, commission and bonus are not pay. Every tier is kept, with its title as the label (capped at 100 characters), matching ADR 0003's "any range passes".
- **Interval:** must be `1 YEAR|MONTH|WEEK|DAY|HOUR`. Anything else skips that range with a warning.
- **Remote:** `workplaceType` decides first. Remote is True; Hybrid and OnSite are False. Then `isRemote`. Then "remote" in the location text.
- **Location:** `location` plus each `secondaryLocations[].location`, joined with `; `.
- **Country:** the primary address country, converted to its code with pycountry. Unknown names give "".
- **Unlisted postings** (`isListed: false`) are skipped.
- **Description:** `descriptionPlain`, falling back to `descriptionHtml` converted to text.
- **Company** is the board slug. **Company link** is `https://jobs.ashbyhq.com/{slug}`.
- When there is no salary tier, the pay-from-description step (ADRs 0009 and 0010) runs, as for every source.

### Posting dates
- `Posting.posted` is the board's published date, stored as a UTC `YYYY-MM-DD`. If it's missing or unreadable, it is "".
- **Future dates are valid.** Converting to UTC can make a posting look dated "tomorrow" (for example, a 10:30 pm Eastern posting). Nothing rejects or drops a future date. **Any future date filter must treat a date after today as age 0, never as excluded.** Tests guard this at the Posting, date helper and full-run levels.

### Last-seen tracking
- `seen.json` entries gain `posted` and `last_seen`. Every run moves `last_seen` to today for each fetched posting already in `seen.json`.
- A posting from a board that failed today is not fetched, so its `last_seen` does not move. "Not seen" only counts when its board loaded fine.
- Nothing acts on `last_seen` yet. It is the data for a later "closed" status (taken down with no action taken).
- Decisions copy `posted` but not `first_seen` or `last_seen`.
- The results CSV has a `posted` column.

## Evidence
- **Live check of `ashby.fetch` on the six boards:** every posting parsed, with no warnings, and every posting has a `posted` date.
- **US postings with pay** (structured, then after the description step):

| Board | US postings | Structured | After description step |
|---|---|---|---|
| openai | 670 | 670 | 670 |
| crusoe | 286 | 1 | 277 |
| clera | 175 | 74 | 117 |
| fluidstack | 224 | 224 | 224 |
| leland | 192 | 0 | 0 (no pay anywhere) |
| talkiatry | 184 | 183 | 183 |

## Consequences
- Every source now gives a posting date, which a recency filter can use later.
- `seen.json` changes on every run, because `last_seen` moves.
- Possible duplicates across boards are tracked separately: the same job can appear on more than one board.
