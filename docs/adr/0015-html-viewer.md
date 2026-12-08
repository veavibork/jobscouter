# 0015. The HTML viewer

Date: 2026-12-07
Status: Accepted. All six steps are built (issue #9).

## Context
- A markdown file per run can't sort or filter and has no buttons. The user wants a paginated HTML viewer instead.
- The user wants real action buttons and a "run now" button (ADR 0012).
- The user's routine: look through new postings, pick the ones they want Claude's opinion on, then decide. Claude is not meant to see every posting (ADR 0014).
- Everything the viewer needs already exists: the postings store and `decisions.csv` (ADR 0013), and the AI labels (ADR 0014).
- Posting text and AI reasons are untrusted.

## Decisions

### Serving
- `python -m jobscouter view` starts a local server with Python's built-in `http.server` and opens the page in the browser.
  - A static HTML file was considered. A page opened from disk can't write files, so it could have no action or "run now" buttons.
- The server listens on `127.0.0.1` only, on a free port.
- Each session gets a random key (`secrets.token_urlsafe(32)`). Every path starts with `/<key>/`; any other path, and any file not on a short list, gets 404.
- The key is a secret. The server logs no requests. `view` opens the browser without printing the address; only `view --no-browser` prints it, because then the user has to paste it.
- Requests whose `Host` isn't the server's own address are refused. Requests that change anything must also come from the server's own `Origin`. Together these keep other web pages, and DNS rebinding, from reaching it.
- Every response sets a strict Content-Security-Policy (only the page's own script and styles, no inline script, no other sites), plus `no-referrer`, `nosniff`, `no-store` and frame blocking. `no-referrer` keeps the key out of requests to posting links.
- JSON escapes `<`, `>` and `&`.

### The page
- `favicon.ico` is the user's own icon.
- Plain HTML, CSS and one script file. No framework, no build step, nothing to install.
- Untrusted text is inserted with `textContent`, never as HTML. Only `https://` links are made, and they open in a new tab with `noopener noreferrer`.
- Paging and sorting happen in the page. Descriptions load only when the user opens a posting.

### Search
- A row matches when every word in the search box appears in it, ignoring case.
- The page filters at once on the text it already has: title, company, location, AI gaps, AI reason and notes.
- 300 ms after typing stops, the page sends `GET /<key>/api/search?q=...`. The server searches the same fields plus the stored description, and returns the matching uids. The page shows rows matched by either check. Answers to an older query are ignored.
- A search over 200 characters or 20 words isn't sent (400 if it is). The page says descriptions weren't searched, and keeps its own matches. Server errors show the same way.

### What it shows
- Every posting with a row in `decisions.csv`, joined with its stored data. A row whose posting is missing from the store still shows, with the title and link from `decisions.csv`.
- Four columns: a narrow one for the checkbox and number, then posting, company, and the user's action. Each posting takes up to five lines:
  1. Checkbox, title (linked to the posting), company (linked to its board), action drop-down.
  2. In small text: the number, "posted · updated" dates (plus a badge if the posting is gone from its board), the arrangement, and the pay.
  3. Only once reviewed: the AI label, and across the last two columns the AI gaps as badges above the AI reason.
  4. The first 200 characters of the description in small text, and the notes box across the last two columns.
  5. "show full description", which opens the full text in a row below at normal size, "Save note", and three quick-action buttons, `skipped`, `review me` and `will apply`, side by side in the last column.
- The arrangement is `remote`, `possibly hybrid` (the hybrid check found conditional wording, ADR 0017), `hybrid or office` (not remote, or the hybrid check found a stated requirement) or `not stated`. The stored data can't tell hybrid from fully in-office. Hovering shows the hybrid check's sentence.
- Pay shows one range without its label: the lowest range (by its top) that meets the user's `min_annual`, or the highest range when none does, cut to 40 characters. Hovering shows every range with its label. Location text and the US verdict are not shown.
- Data is read fresh on every request, so edits to `decisions.csv` show on reload. Problems in the file are listed at the top of the page.
- The default order is newest posted first; postings with no posted date go last, in `decisions.csv` order. The page adds no ranking of its own; sorting and ranking rules are meant to be set by the user later, like filters (the rules engine). Other sorts: newest added (the order of `decisions.csv`), pay, date shown, company. Filters cover action, AI label, "has gaps" (a checkbox that keeps postings with at least one AI gap), and gone or still listed.
- The action filter also offers "in progress": every action except `open`, `skipped`, `closed` and `was rejected`. The server sends that list with the postings, so a new action counts as in progress unless it is added to the settled ones.
- Showing every stored posting, including ones the filters reject, is left for the rules engine.

### Changing an action
- Each posting has an action drop-down. Picking a value sends `POST /<key>/api/action` with a list of uids (here, one), the action and the file's version (a SHA-256 of `decisions.csv` as the page loaded it).
- The server only accepts it with the right key and `Host`, an `Origin` of its own address, `Content-Type: application/json`, and a body under 1 MB (enough for about 50,000 uids). Anything else changes nothing (403, 404, 413, 415 or 400).
- If the version doesn't match the file on disk, the save is refused (409) and the page asks the user to reload. A value the user set by hand is never overwritten unseen.
- Only the listed rows change, all in one write or none. A uid not in the file refuses the whole save (404). Each row's cells are read, the action is set, and the row is written back with its own line ending. Every other byte stays the same, including a byte-order mark, blank lines and other rows' quoting. The file is written through a temp file and a rename. Saves are one at a time.
- The list of actions comes from the server, so the page and `decisions.csv` can't disagree.
- The quick-action buttons save through the same path as the drop-down. Each works only from earlier steps, so one click can't undo a later step such as `have applied`; otherwise it is greyed out. The button for the current action shows in bold.
  - `skipped`: from `open`, `review me`, `skipped` or `reviewed`.
  - `review me`: from `open`, `review me` or `skipped`.
  - `will apply`: from `open` or `reviewed`.
- Clicking a quick-action button, or picking `skipped` in the drop-down, closes the posting's full description if it is open.
- A save records today's date in `updated` for each row whose action changed (ADR 0013), and the page shows it under the action. Unknown uids and actions are refused before anything is written.
- A row whose action wasn't recognized can be fixed from the page; its warning goes away.
- If the same posting has two rows, the first one changes.
- Saves to `decisions.csv` share one path: refused while a job runs (409), refused if the version is stale (409), refused for an unknown uid (404), then the column is added if the file lacks it, then the rows are written.

### Editing notes
- Each posting has a notes box with a "Save note" button, which turns on once the text differs from what was saved. It sends `POST /<key>/api/notes` with the uid, the notes and the file's version, under the same checks as actions.
- Notes are the user's own text. Line breaks are kept, with Windows line breaks stored as plain `\n`; other control characters, or more than 2,000 characters, refuse the save (400). Notes get no formula guard.
- Saving a note doesn't change `updated`.

### Selecting several postings
- Each posting has a checkbox. "Select all N matching" selects every posting that matches the current search and filters, on every page.
- Changing the search or a filter clears the selection, so a hidden posting is never changed by accident. Sorting and paging keep it.
- One drop-down and "Apply to selected" set the action of every selected posting that doesn't already have it.
- Before saving, the browser asks to confirm, with the number of postings and a count of their current actions (for example "open: 32, have applied: 1"). A value set by hand is never changed without that prompt.

### Get jobs and Review jobs
- "Get jobs" runs `python -m jobscouter run --home <folder> --progress`. "Review jobs" runs `python -m jobscouter review --home <folder>`, and is greyed out when no posting is marked `review me`.
- Each job is a separate process started with the same Python (`sys.executable`), with a fixed list of arguments and no shell. It does exactly what the terminal command does, and the server shares no state with it.
- Starting a job is `POST /<key>/api/job` with `{"kind": "run"}` or `{"kind": "review"}`. It has the same checks as saving an action: key, `Host`, `Origin`, JSON content type, body size. Any other kind is refused (400).
- One job at a time. A second start while one runs is refused (409).
- While a job runs, the server refuses action saves (409), because the job may rewrite `decisions.csv`. Job start and saves share one lock, so a save can't slip in between.
- With `--progress`, `run` prints `progress: board N of M` to stderr before each board. The server reads the job's stderr as it arrives. It keeps the latest progress line (capped at 80 characters) and leaves those lines out of the summary.
- The page asks `GET /<key>/api/job` once a second for `{kind, running, code, output, progress, seconds}`. While the job runs, the status line shows the progress and the time so far (for example "Getting jobs… board 120 of 396 · 1:42"), so a stuck job is visible. When the job ends, the status line shows how long it took. A "Last job summary" section (the terminal output, as plain text) appears collapsed, and the postings reload. A page reloaded mid-job picks the job back up.
- A job has no time limit of its own; the AI pass has its per-call timeout (ADR 0014).

### Build order (one pull request each)
1. This ADR.
2. Read-only viewer: server, table, search, sort, paging.
3. Action buttons.
4. Checkboxes, select all, and bulk actions.
5. "Get jobs" and "Review jobs" buttons.
6. Remove the digest and `latest.csv`. The viewer shows everything they did, and `decisions.csv` opens in a spreadsheet.

## Consequences
- The tool gains a long-running command. It stops when the user closes it.
- Running `run` or `review` in a terminal while the viewer is also saving isn't guarded; the viewer only knows about its own jobs.
- The page is tested with Python tests of the server and by hand in a real browser.
