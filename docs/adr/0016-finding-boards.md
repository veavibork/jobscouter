# 0016. Finding a company's job board

Date: 2026-12-07
Status: Accepted

## Context
- A watchlist needs each company's board name on each source, and the user knows company names, not board names.
- Probes on 2026-12-07:
  - A board that doesn't exist returns HTTP 404 on Greenhouse, Lever and Ashby.
  - Ashby can return 200 with no jobs for a board that exists but has nothing posted. Saved as `tests/fixtures/ashby/empty_board.json`.
  - Greenhouse's `boards/<name>` endpoint returns the board's display name. Ashby and Lever have no such field.
  - Board names can belong to a different company than expected: Greenhouse's `remote` is "General Assembly Remote Jobs", not Remote. Saved as `tests/fixtures/greenhouse/board_remote.json`.

## Decisions
- `python -m jobscouter find "Company Name" ...` tries a few board names per company on each source:
  - all words joined (`bluesky`), then joined with hyphens (`blue-sky`);
  - for names ending in `.ai`, `.io`, `.com` or `.co`, the same without the ending (`orbit`).
- Per source it stops at the first board with jobs. A 404 (`BoardNotFound`) means try the next name. Any other failure is reported as "couldn't check", not as "not found".
- A board with 0 jobs is reported apart, since the name may be wrong or the company isn't hiring.
- For Greenhouse boards it also prints the board's display name, so a wrong company stands out. The name is untrusted and printed as plain text.
- `find` only prints. It ends with ready-to-copy `watchlist.yml` lines; it never edits the watchlist.
- Requests go one at a time. About 35 companies take a minute.

## Consequences
- Companies on other systems (for example Workday) show as "not on Greenhouse, Lever or Ashby".
- Ashby and Lever boards can't be checked by name automatically; the user confirms them.
