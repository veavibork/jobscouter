# 0013. Postings store and decisions file

Date: 2026-12-07
Status: Accepted

## Context
- If only matches are kept, a filter change only affects future fetches.
- The user wants three separate stores, so corruption or a rollback in one never spreads to the others:
  - the postings, changed only when a fetch adds or updates a posting;
  - the user's filters;
  - the user's decision on each posting.
- The user edits decisions by hand, with an `action` column (ADR 0012).
- Descriptions are large. One run of 17 boards (5,386 postings) made a 38 MB store. Saving to it and reading it back took about half a second.

## Decisions

### Three stores

| Store | File | Written by |
| --- | --- | --- |
| Postings | `local/state/postings.db` | the fetch step only |
| Filters | `local/config/*.yml` | the user only |
| Decisions | `local/decisions.csv` | the tool appends rows; the user edits them |

A posting is **new** when it matches the filters and has no row in `decisions.csv`.

### Postings store
- **SQLite** (Python's built-in `sqlite3`).
  - Each run's changes are one transaction, so a crash leaves the previous state intact.
  - Only changed rows are written; the file is never rewritten whole.
  - JSONL was considered. Every run updates `last_seen` on thousands of postings, so JSONL means rewriting the whole file or appending full copies that grow by megabytes per run.
- It holds **every** fetched posting, including ones the filters reject, so filter changes apply to stored postings.
- Each posting is stored as the source returned it, before pay is read from the description (ADR 0009), so extractor fixes apply to stored postings too.
- Each row has `first_seen`, `last_seen`, `changed` (the last date its content changed) and `gone_since`.
  - A posting missing from a board that fetched successfully gets `gone_since` set. If it comes back, `gone_since` is cleared.
  - A board that fails changes none of its postings.
- No history of old versions is kept. An update replaces the posting.
- No pruning. Postings stay after they leave their board.
- The schema version is stored in the file. An unreadable file or an unknown version stops the run (exit 2).

### Decisions file
- Plain UTF-8 CSV. Columns: `uid`, `action`, `title`, `company`, `url`, `shown`, `updated`, `ai_label`, `ai_gaps`, `ai_reason` (ADR 0014), `notes`.
- Actions: `open`, `review me`, `reviewed`, `will apply`, `have applied`, `interviewing`, `was rejected`, `skipped`, `closed`. Case and surrounding spaces are ignored.
- For each new match the tool appends one row with `action` set to `open` and `shown` set to the run date.
  - Title and company cells get the spreadsheet formula guard (ADR 0006).
  - The existing bytes of the file are copied unchanged; the new rows go after them. The result is written to a temp file and renamed over the original.
- A run never changes or removes an existing row. Columns the user adds are kept.
- `updated` is the date of the last action change. The viewer and `review` set it when they change a row's action to a different one; saving the same action keeps the old date. New rows leave it blank.
  - A file without the column gets it added at the end of its header line, and its rows are left as they are. A run does this and lists it under "Notes" in its summary. A viewer save or `review` that changes an action also adds it, silently. A dry run doesn't.
- Right before appending, the run re-reads the file. If it changed since the run loaded it (for example, the user saved an action in the viewer), the new rows go after the current content and nothing is lost.
- The other writers are the viewer's action buttons (ADR 0015) and `review`, which fills `ai_label`, `ai_gaps` and `ai_reason` and sets the action to `reviewed` (ADR 0014). Each rewrites only the rows it changes.
- A bad row is skipped, not fatal. The run summary warns with the line number on every run until it is fixed.
  - An unknown or blank action: the posting still counts as shown, and its action is treated as unknown.
  - The same `uid` on two rows: both line numbers are named, and the posting still counts as shown.
  - A blank `uid`: the row is ignored.
- A missing `uid` or `action` column, or a file that isn't valid CSV, stops the run (exit 2). Nothing is appended to a file that can't be read.
- If the file can't be written (for example, it is locked by another program), the run fails with a clear message.
- A posting with any row is never shown as new again. A row the user deletes makes that posting new again.

### Gone from board
- If a posting the user marked `will apply`, `have applied` or `interviewing`, or one whose action is unknown, gets `gone_since` set in this run, the run summary lists it under "Gone from boards (yours to check)". The viewer marks every gone posting. Its action is not changed.

### Run order
1. Load config, the postings store and the decisions file. A setup error stops the run before anything is written.
2. Fetch. If every board fails, exit 1 and change nothing.
3. Save fetched postings in one transaction.
4. Filter every posting that isn't gone. Read pay from descriptions at this step.
5. Append the new matches to `decisions.csv`.

If step 5 fails after step 3, the postings store is up to date and the new matches show as new again on the next run.

## Consequences
- Rolling back `decisions.csv` makes the rolled-back postings show as new again. Rolling back `postings.db` leaves decisions untouched.
- The postings store can't be read in a text editor. A free SQLite viewer opens it, and an `export` command to JSONL can be added if wanted.
- The store grows without limit until pruning is added.
- Issue #4 (title analysis) gets every fetched title, not only matches.
