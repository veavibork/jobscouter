# 0015. The HTML viewer

Date: 2026-12-07
Status: Accepted. Not built yet; it lands in steps (issue #9). ADRs 0006, 0013 and 0014 are updated as each step lands.

## Context
- The markdown digest caps at `digest.max_items`, can't sort or filter, and has no buttons. The user deprecated it in favor of a paginated HTML viewer.
- The user wants real action buttons and a "run now" button (ADR 0012).
- Everything the viewer needs already exists: the postings store and `decisions.csv` (ADR 0013), and the AI labels (ADR 0014).
- Posting text and AI reasons are untrusted.

## Decisions

### Serving
- `python -m jobscouter view` starts a local server with Python's built-in `http.server` and opens the page in the browser.
  - A static HTML file was considered. A page opened from disk can't write files, so it could have no action or "run now" buttons.
- The server listens on `127.0.0.1` only, on a free port.
- Each session gets a random key, part of the URL the browser opens. Every request must carry it.
- Requests whose `Host` isn't the server's own address are refused. Requests that change anything must also come from the server's own `Origin`. Together these keep other web pages, and DNS rebinding, from reaching it.
- Every response sets a strict Content-Security-Policy: only the page's own script and styles, no inline script, no other sites.

### The page
- Plain HTML, CSS and one script file. No framework, no build step, nothing to install.
- Untrusted text is inserted with `textContent`, never as HTML. Links are only posting URLs, which are already checked to be `https://`.
- Paging, search and sorting happen in the page. Descriptions load only when the user opens a posting.

### What it shows
- Every posting with a row in `decisions.csv`, joined with its stored data: pay, locations, posted date, and whether it is gone from its board.
- The default view shows open postings first. Filters cover action, AI label, and gone or still listed.
- Showing every stored posting, including ones the filters reject, is left for the rules engine.

### Changing an action
- A button changes only that row's `action`. Every other byte of `decisions.csv` stays the same, and the file is written through a temp file and a rename.
- If `decisions.csv` changed on disk since the page loaded it, the save is refused and the page asks the user to reload. A value the user set by hand is never overwritten unseen.
- Notes are not editable in the viewer yet.

### Run now
- Runs the same steps as `python -m jobscouter run`, one run at a time, then shows the run summary on the page.

### Build order (one pull request each)
1. This ADR.
2. Read-only viewer: server, table, search, sort, paging.
3. Action buttons.
4. "Run now".
5. Remove the digest, and `latest.csv` if the viewer makes it redundant.

## Consequences
- The tool gains a long-running command. It stops when the user closes it.
- The rule "the tool only appends to `decisions.csv`" (ADR 0013) changes in step 3: the viewer also edits the `action` of a row, only when the user clicks.
- The page is tested with Python tests of the server and by hand in a real browser.
