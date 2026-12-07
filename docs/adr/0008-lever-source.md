# 0008. Lever source

Date: 2026-12-07
Status: Accepted

## Context
KICKOFF step 6. Lever's public postings API is `GET https://api.lever.co/v0/postings/{slug}?mode=json`. We probed six live boards (veeva, palantir, ro, spotify, crypto, brillio-2; 1,650 postings) and read the API README (github.com/lever/postings-api).

What we found:
- The response is a JSON list of postings, not an object. All postings came back in one response (veeva: 884 postings, 12 MB). The README documents `skip`/`limit` but no default or maximum. We have not verified whether very large boards are cut off.
- `salaryRange` is `{min, max, currency, interval}`, as KICKOFF says. It is optional and was present on only 66 of 1,650 postings. The README does not list interval values. We saw `per-year-salary` and `per-hour-wage`.
- **Most US Lever postings put pay only in the description text.** For example, 422 of 446 veeva US postings and 197 of 238 palantir US postings have a dollar range in the text and no `salaryRange`.
- The pay field has junk: `1–1 INR` placeholders, and `140–150 per-year-salary` for a $140k job.
- Each posting has `country`, an ISO 3166-1 alpha-2 code (README: "or null to indicate an unknown country"). It is only one code, even for multi-location postings.
- The README lists `workplaceType` as `unspecified`, `on-site`, `remote`, or `hybrid`. Live data uses `onsite`, not `on-site`.
- No company name field.
- A missing board returns HTTP 404 `{"ok":false,"error":"Document not found"}`.
- EU companies use a separate host (`api.eu.lever.co`). The README does not say how to tell which host a company uses.

## Decisions
- **Pay** comes only from `salaryRange`. Interval values must match `per-(year|month|week|day|hour)-(salary|wage)`. Any other value (for example `one-time`) skips the range, with a warning.
- **Annual amounts under 1,000 are read as thousands** (`140–150` becomes $140,000–$150,000) and labelled `read as thousands`. Annual amounts under 10 are placeholders: the range is dropped, so the posting counts as "pay not listed" and follows `require_listed`. Other intervals are not adjusted.
- **Pay in the description text** is handled by a separate, rule-based step in the next PR. It applies to every source. `salaryDescriptionPlain` is added to the description, so that step can see it.
- **`Posting.country`** (new, optional) holds the ISO code. The location check uses the text first and the code only when the text is unclear. On the six live boards this cut "location unclear" from 97 postings to 0.
- **Location** is all of `categories.allLocations` joined with `; `, falling back to `categories.location`.
- **Remote:** `remote` is True. `hybrid`, `onsite` and `on-site` are False. Otherwise, "remote" in the location text means True, else unknown.
- **Description:** `descriptionPlain` (it already contains the opening and body), each list heading and its items, `additionalPlain`, then `salaryDescriptionPlain`.
- **Company** is the board slug. **Company link** is `https://jobs.lever.co/{slug}`.
- **EU-hosted boards are not supported** (ADR 0004: US only). The not-found error says so.
- Greenhouse and Lever now share one fetch helper (`sources/_fetch.py`): slug check, timeout, error messages.

## Consequences
- Until the text-pay step lands, most Lever postings show "pay not listed". With `require_listed: true` they are dropped.
- If Lever adds interval values, those ranges are skipped with a warning until we map them.
