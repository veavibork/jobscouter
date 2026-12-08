# 0006. State files and run order

Date: 2026-12-07
Status: Accepted

## Context
Each run must remember what it has fetched, what it has shown and what the user decided. It must never lose any of them. Posting text is untrusted and goes into files the user opens and into their terminal.

## Decisions

### Personal folder
Everything personal lives in `local/` (ADR 0012), which git ignores:
- `local/config/`: `filters.yml` and `watchlist.yml`. `python -m jobscouter init` copies the examples from `config/` and never overwrites existing files.
- `local/state/postings.db`: every fetched posting (ADR 0013).
- `local/decisions.csv`: one row per posting shown, with the user's action (ADR 0013). The viewer reads it (ADR 0015), and it opens in any spreadsheet.

`--home` points the tool at a different personal folder.

### Run order (`python -m jobscouter run`)
1. Load and check the config. If `local/config/` is missing, it says to run `init`. Load the decisions file and check the postings store. Setup errors exit with code 2 before anything is written.
2. Fetch every board. A passing error (HTTP 429, 500, 502, 503, 504 or a dropped connection) is retried twice, after 2 then 6 seconds; a source can set longer waits. On a 429, a `Retry-After` of up to 120 seconds replaces the wait, and a longer one ends the retries. A timeout is not retried, since each one already takes 30 seconds. A failing board is reported and skipped; its stored postings are left as they are. If a board still gets 429 after its retries, the rest of that source's boards are skipped for the run and counted in the report under "Skipped after a rate limit". **If every board fails, exit 1 and change nothing**, so the user never sees a false "0 new".
3. Save the fetched postings to the store in one transaction.
4. Read pay from descriptions (ADRs 0009 and 0010) and filter every stored posting still on its board (ADR 0005). Postings with a row in `decisions.csv` are not new.
5. If `ai_pass.enabled`, label the new matches (ADR 0014). Append the new matches to `decisions.csv`. If that fails, exit 1; the new matches show as new again next run.
6. Print a run summary: boards ok and failed, postings fetched, postings on boards in the store, pay read from descriptions, new matches, drops by rule, AI labels, postings the user is pursuing that left their board (listed one per line), problems (skipped rows, AI pass failures, old config keys), and unsupported sources.

`--dry-run` does steps 1 to 4 without saving, then lists each new match on one line: title, company, uid, link and pay. It writes nothing.

Output is written as UTF-8 so any character in a posting prints on Windows consoles.

### Escaping untrusted text
- In `decisions.csv`, title, company and AI reason cells starting with `= + - @`, tab or carriage return get a leading `'`, so spreadsheets don't run them as formulas.
- In the terminal (the dry-run list and the run summary), posting text loses control and format characters, including escape sequences, and line breaks are flattened. Long text is cut and ends with `…`.
- In the viewer, text is inserted as plain text, never as HTML (ADR 0015).

### Old config keys
- `filters.yml` once had a `digest:` section. It is ignored, and the run summary says it can be deleted. Any other unknown key is still an error.

## Consequences
- The user reviews matches in the viewer (ADR 0015). There is no separate results file or digest.
- Folders that older versions wrote, `local/digests/` and `local/results/`, are left alone. The user can delete them.
