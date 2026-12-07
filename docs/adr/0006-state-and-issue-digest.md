# 0006. State files and the Issue digest

Date: 2026-12-07
Status: Superseded by ADR 0012 (local-only, manual runs).

## Context
Each run opens one GitHub Issue listing new matches. The user ticks **applied** or **skip** under each posting. The next run must record those choices, never overwrite a decision the user made, and never let posting text (untrusted) change what the Issue does.

## Decisions

### State files (`state/` in the user's private repo)
- `seen.json`: every posting shown, with first-seen date, title, company, and URL.
- `decisions.json`: `applied` or `skipped` per posting, with date, issue number, title, company, and URL. The title is kept so future title analysis (issue #4) can learn from the user's choices. Extra fields the user adds by hand are preserved.
- `attention.json`: problems to show the user in the next Issue.
- `issues.json`: digest Issue numbers already processed (last 200).
- An unreadable or malformed state file **stops the run**. Resetting would re-show every posting and could lose decisions.
- Files are written atomically (temp file, then rename) with sorted keys, so diffs stay small.

### Reading ticks
- Each checkbox line carries a hidden marker, `<!-- jobscouter:applied:greenhouse:123 -->`. The parser only accepts lines that match our exact format, so ticks map to postings by ID, not by title.
- Posting IDs and source names are restricted to safe characters (`Posting` validation), so an ID can never close the marker early.
- Conflicts are never resolved silently:
  - Both boxes ticked: nothing recorded, flagged.
  - Tick disagrees with an existing decision: the existing decision is kept, flagged.
- Flags appear under "Needs your attention" in the next Issue. If a run has no new matches (no Issue), flags wait for the next Issue.

### Crash safety
- A run reads ticks from **open** digest Issues, plus **closed** ones updated in the last 14 days that are not yet in `issues.json`. Then it closes the open ones.
- If a run closes an Issue but its state commit fails, the next run finds that Issue in the closed list, not yet processed, and records its ticks again. Re-recording the same decision is a no-op.

### The Issue
- Title: `jobscouter: N new (YYYY-MM-DD)`, where N counts every new match. Assigned to the repo owner; if GitHub refuses the assignee (HTTP 422), the Issue is created without one.
- Sorted by best yearly pay, highest first; postings without pay last.
- Shows up to `digest.max_items`, capped at 60,000 characters (GitHub's limit is 65,536). The rest are listed in `results/latest.csv`, and all are marked seen.
- No Issue when there are zero new matches. `results/latest.csv` is still written.

### Escaping untrusted text
Tested against GitHub's own renderer (`POST /markdown`, gfm mode, repo context) on 2026-12-07:
- **Backslash-escaping alone does not stop `@mentions` or `#123` issue links.** GitHub links them anyway.
- **HTML entities do not stop issue links either**: `&#35;3` still links issue #3.
- `GH-3` is also an issue reference.
- What works: backslash-escape all ASCII punctuation, then insert a word joiner (U+2060, invisible) after `@ # : / . -`. Result: no mentions, issue links, links, images, HTML, emphasis, or emoji, and the visible text is unchanged.
- Line breaks are flattened, so a title cannot inject a fake checkbox line.
- The posting link uses fixed text ("View posting"), and the URL is percent-encoded except for a safe set.
- In the CSV, cells starting with `= + - @` get a leading `'` so spreadsheets don't run them as formulas.

### GitHub API
- REST API version `2026-03-10` (the newest supported on 2026-12-07). It drops the singular `assignee` field; we only use `assignees`.
- The issues endpoint also returns pull requests; they are filtered out.
- Pagination only follows `next` links on `api.github.com`, so the token is never sent elsewhere.
- Error messages never include the token.

## Consequences
- Titles copied out of the Issue contain invisible word joiners. The CSV has the plain text.
- If the user changes a decision by ticking the other box, they get a flag, not a change. To change a decision, they edit `state/decisions.json`.
