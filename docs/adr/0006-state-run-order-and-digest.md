# 0006. State files, run order, and the digest

Date: 2026-12-07
Status: Accepted

## Context
Each run must remember what it has already shown and what the user decided. It must never lose either. Posting text is untrusted and goes into files the user opens.

## Decisions

### Personal folder
Everything personal lives in `local/` (ADR 0012), which git ignores:
- `local/config/`: `filters.yml` and `watchlist.yml`. `python -m jobscouter init` copies the examples from `config/` and never overwrites existing files.
- `local/state/`: the state files below.
- `local/results/latest.csv`: every new match from the latest run.
- `local/digests/YYYY-MM-DD.md`: the digest for each run with new matches. A second run on the same day writes `YYYY-MM-DD-2.md`, and so on.

`--home` points the tool at a different personal folder.

### State files (`local/state/`)
- `seen.json`: every posting shown, with first seen, last seen and posted dates, title, company and URL. Title and company are kept for later title analysis (issue #4).
- `decisions.json`: `applied` or `skipped` per posting. Postings in it are never shown again. Extra fields the user adds by hand are kept.
- An unreadable or malformed state file **stops the run** (exit 2). Resetting would show every posting again and could lose decisions.
- Files are written atomically (temp file, then rename) with sorted keys.

### Run order (`python -m jobscouter run`)
1. Load and check the config. If `local/config/` is missing, it says to run `init`. Setup errors exit with code 2.
2. Load state.
3. Fetch every board. A failing board is reported and skipped. **If every board fails, exit 1 and change nothing**, so the user never sees a false "0 new".
4. Filter (ADR 0005). Postings already in state are not new.
5. Write `latest.csv`, mark the new matches as seen, move `last_seen` forward (ADR 0011), write the digest if there are new matches, then save state.
6. Print a run summary: boards ok and failed, postings fetched, pay read from descriptions, new matches, drops by rule, the digest path, and unsupported sources.

`--dry-run` prints the digest and writes nothing.

Output is written as UTF-8 so any character in a posting prints on Windows consoles.

### The digest
- A markdown file. Its heading is `jobscouter: N new (YYYY-MM-DD)`, where N counts every new match.
- Sorted by best yearly pay, highest first; postings without pay come last.
- Shows up to `digest.max_items`. The rest are in `latest.csv`, and all of them are marked seen.
- Each posting is two lines. Line 1: a linked title and the company. Line 2: pay, location, and whether the location reads as US.

### Escaping untrusted text
- All ASCII punctuation is backslash-escaped. A word joiner (U+2060, invisible) goes after `@ # : / . -`, so bare URLs, emails and mentions don't turn into links.
- Line breaks are flattened, so a title can't start its own heading or list.
- This was tested against GitHub's markdown renderer on 2026-12-07: no links, images, HTML, emphasis or mentions got through. It hasn't been tested against other markdown viewers.
- Posting URLs are percent-encoded except for a safe set.
- In the CSV, cells starting with `= + - @`, tab or carriage return get a leading `'`, so spreadsheets don't run them as formulas.

## Consequences
- Titles copied out of the digest contain invisible word joiners. The CSV has the plain text.
- The raw digest file is full of backslashes. It reads cleanly in a markdown preview.
- To change a decision, the user edits `decisions.json`.
