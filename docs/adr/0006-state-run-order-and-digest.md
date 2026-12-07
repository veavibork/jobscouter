# 0006. State files, run order, and the digest

Date: 2026-12-07
Status: Accepted

## Context
Each run must remember what it has fetched, what it has shown and what the user decided. It must never lose any of them. Posting text is untrusted and goes into files the user opens.

## Decisions

### Personal folder
Everything personal lives in `local/` (ADR 0012), which git ignores:
- `local/config/`: `filters.yml` and `watchlist.yml`. `python -m jobscouter init` copies the examples from `config/` and never overwrites existing files.
- `local/state/postings.db`: every fetched posting (ADR 0013).
- `local/decisions.csv`: the user's action on each posting shown (ADR 0013).
- `local/results/latest.csv`: every new match from the latest run.
- `local/digests/YYYY-MM-DD.md`: the digest for each run that has something to show. A second run on the same day writes `YYYY-MM-DD-2.md`, and so on.

`--home` points the tool at a different personal folder.

### Run order (`python -m jobscouter run`)
1. Load and check the config. If `local/config/` is missing, it says to run `init`. Load the decisions file and check the postings store. Setup errors exit with code 2 before anything is written.
2. Fetch every board. A failing board is reported and skipped. **If every board fails, exit 1 and change nothing**, so the user never sees a false "0 new".
3. Save the fetched postings to the store in one transaction.
4. Read pay from descriptions (ADRs 0009 and 0010) and filter every stored posting still on its board (ADR 0005). Postings with a row in `decisions.csv` are not new.
5. If the AI pass is on, label the new matches (ADR 0014). Append the new matches to `decisions.csv`. If that fails, exit 1; the new matches show as new again next run.
6. Write `latest.csv`, and the digest if there are new matches or postings in "Gone from boards".
7. Print a run summary: boards ok and failed, postings fetched, postings on boards in the store, pay read from descriptions, new matches, drops by rule, AI labels, gone from boards, the digest path, problems (skipped rows, AI pass failures), and unsupported sources.

`--dry-run` prints the digest and writes nothing.

Output is written as UTF-8 so any character in a posting prints on Windows consoles.

### The digest
- A markdown file. Its heading is `jobscouter: N new (YYYY-MM-DD)`, where N counts every new match.
- Sorted by best yearly pay, highest first; postings without pay come last.
- Shows up to `digest.max_items`. The rest are in `latest.csv`, and every new match gets a row in `decisions.csv`.
- Each posting is two lines. Line 1: a linked title and the company. Line 2: pay, location, and whether the location reads as US.
- With the AI pass on, a labeled posting gets a third line with its label and reason, and `probably skip` postings move to a "Probably skip (AI)" section (ADR 0014).
- A "Gone from boards" section lists postings the user is pursuing that left their board in this run (ADR 0013).

### Escaping untrusted text
- All ASCII punctuation is backslash-escaped. A word joiner (U+2060, invisible) goes after `@ # : / . -`, so bare URLs, emails and mentions don't turn into links.
- Line breaks are flattened, so a title can't start its own heading or list.
- This was tested against GitHub's markdown renderer on 2026-12-07: no links, images, HTML, emphasis or mentions got through. It hasn't been tested against other markdown viewers.
- Posting URLs are percent-encoded except for a safe set.
- In the CSV, cells starting with `= + - @`, tab or carriage return get a leading `'`, so spreadsheets don't run them as formulas.

## Consequences
- Titles copied out of the digest contain invisible word joiners. The CSV has the plain text.
- The raw digest file is full of backslashes. It reads cleanly in a markdown preview.
- To change a decision, the user edits `decisions.csv`.
