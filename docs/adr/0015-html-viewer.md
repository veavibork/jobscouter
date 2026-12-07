# 0015. The HTML viewer

Date: 2026-12-07
Status: Accepted. Steps 1 to 3 are built; steps 4 to 6 land next (issue #9). ADRs 0006, 0013 and 0014 are updated as each step lands.

## Context
- The markdown digest caps at `digest.max_items`, can't sort or filter, and has no buttons. The user deprecated it in favor of a paginated HTML viewer.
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
- Paging, search and sorting happen in the page. Descriptions load only when the user opens a posting.

### What it shows
- Every posting with a row in `decisions.csv`, joined with its stored data: pay (including pay read from the description), locations, US verdict, posted date, and whether it is gone from its board. A row whose posting is missing from the store still shows, with the title and link from `decisions.csv`.
- Data is read fresh on every request, so edits to `decisions.csv` show on reload. Problems in the file are listed at the top of the page.
- The default view shows `reviewed`, then `review me`, then `open` postings first, then the rest, each by pay. Filters cover action, AI label, and gone or still listed.
- Showing every stored posting, including ones the filters reject, is left for the rules engine.

### Changing an action
- Each posting has an action drop-down. Picking a value sends `POST /<key>/api/action` with the posting's uid, the action and the file's version (a SHA-256 of `decisions.csv` as the page loaded it).
- The server only accepts it with the right key and `Host`, an `Origin` of its own address, `Content-Type: application/json`, and a body under 10 KB. Anything else changes nothing (403, 404, 413, 415 or 400).
- If the version doesn't match the file on disk, the save is refused (409) and the page asks the user to reload. A value the user set by hand is never overwritten unseen.
- Only that row changes: its cells are read, the action is set, and the row is written back with its own line ending. Every other byte stays the same, including a byte-order mark, blank lines and other rows' quoting. The file is written through a temp file and a rename. Saves are one at a time.
- The list of actions comes from the server, so the page and `decisions.csv` can't disagree.
- A row whose action wasn't recognized can be fixed from the page; its warning goes away.
- If the same posting has two rows, the first one changes.
- Notes are not editable in the viewer yet.

### Selecting several postings
- Each posting gets a checkbox, plus "select all matching this search" across pages. One drop-down sets the action of every selected posting.
- Before saving, the page says how many rows change and how many of them have `will apply`, `have applied` or `interviewing`, and saves only if the user confirms.

### Get jobs and Review jobs
- "Get jobs" runs the same steps as `python -m jobscouter run`. "Review jobs" runs `python -m jobscouter review`. One at a time; the page shows the summary when done.

### Build order (one pull request each)
1. This ADR.
2. Read-only viewer: server, table, search, sort, paging.
3. Action buttons.
4. Checkboxes, select all, and bulk actions.
5. "Get jobs" and "Review jobs" buttons.
6. Remove the digest, and `latest.csv` if the viewer makes it redundant.

## Consequences
- The tool gains a long-running command. It stops when the user closes it.
- The page is tested with Python tests of the server and by hand in a real browser.
