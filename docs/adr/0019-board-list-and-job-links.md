# 0019. The board list and adding boards from job links

Date: 2026-12-08
Status: Accepted

## Context
- No job platform offers a usable search across companies' boards. MyGreenhouse Jobs needs a sign-in, and its user agreement bans automated access. So new boards are found by hand or from datasets, then checked.
- The user saves job links while applying. Probes on 2026-12-08 of such links found:
  - Direct board links: `job-boards.greenhouse.io/<board>/jobs/<id>`, `jobs.lever.co/<board>/<id>/thanks`, `jobs.ashbyhq.com/<board>/<id>`.
  - Boards embedded in a company's own site, with the job id in the query: `?gh_jid=<digits>` (Greenhouse) or `?ashby_jid=<uuid>` (Ashby). The board name isn't in the link and can differ from the domain (a company at `example.io` can use the Greenhouse board `exampleinc`).
  - Saved links often point to closed jobs, and to boards a company has left (a Greenhouse board returning 404 after the company moved to Ashby).
  - Some company sites build their job list in JavaScript, so the page's HTML doesn't name the board.
- Job sites (LinkedIn, Indeed and similar) collect other companies' postings. They are not company boards.

## Decisions
- `boards.csv` in the personal folder lists candidate boards that aren't on the watchlist. Columns: `source`, `board`, `company`, `status`, `reason`, `found_via`, `date`.
  - Statuses: `new` (not yet judged), `quiet` (checked, nothing matched then; worth re-checking), `ruled out` (the user decided; never re-checked).
  - `watchlist.yml` stays the only list of watched boards. No board is in both.
  - The tool only appends rows. Status changes are the user's, by hand. Rows with an unknown source, an invalid board name or an unknown status are reported and skipped.
  - Board names compare without case.
  - Text from boards gets the formula guard before it is written.
- `python -m jobscouter add-link <links> [--file links.txt]` reads each link:
  - Direct Greenhouse, Lever and Ashby links give the board. The board is fetched: with jobs it is added as `new`, with 0 jobs as `quiet`. A 404 is reported as gone and not added. Other failures are reported as "couldn't check" and not added.
  - Embedded links: board names are guessed from the domain (the `find` guesses, plus the name with `inc` and `hq`). The first board whose jobs include the link's job id is confirmed. Otherwise the first board with jobs is added, with the reason "name guessed". If none exists, the report says to paste the board link from the company's careers page.
  - Greenhouse boards show their display name, so a wrong guess stands out.
  - Boards already watched, already in `boards.csv`, or repeated in the same input are skipped without being added.
  - Workday, other systems (UKG, iCIMS and similar) and job sites are named in the report and not added. Links with no recognizable board say so.
- `add-link` never edits `watchlist.yml`.
- `python -m jobscouter scout [--quiet]` checks the `new` boards in `boards.csv`, or `new` and `quiet` with `--quiet`. `ruled out` boards are never fetched.
  - Each board is fetched and run through the same pay-from-description step and filters as `run`, with no AI pass. All postings count, including ones already in `decisions.csv`, since the question is whether the board is worth watching.
  - The report lists each board's job count, match count, the drop counts by rule, and up to 5 matching titles, boards with the most matches first. Boards that are gone, fail, or are already watched are listed apart.
  - It ends with ready-to-copy `watchlist.yml` lines for boards with matches.
  - `scout` changes no files. Moving a board to the watchlist and setting its status are the user's.

## Consequences
- Links from job sites need one manual step: open the posting and paste the company's own apply link.
- A guessed board can be the wrong company. Its display name (Greenhouse) and the `new` status leave the final call to the user.
