# 0019. Adding boards from job links, and the ruled-out list

Date: 2026-12-08
Status: Accepted

## Context
- No job platform offers a usable search across companies' boards. MyGreenhouse Jobs needs a sign-in, and its user agreement bans automated access. So new boards are found by hand or from datasets, then checked.
- Jobs fill fast. Any waiting stage between finding a board and fetching it on every run costs postings. Fetching a board is cheap.
- The user saves job links while applying. Probes on 2026-12-08 of such links found:
  - Direct board links: `job-boards.greenhouse.io/<board>/jobs/<id>`, `jobs.lever.co/<board>/<id>/thanks`, `jobs.ashbyhq.com/<board>/<id>`.
  - Boards embedded in a company's own site, with the job id in the query: `?gh_jid=<digits>` (Greenhouse) or `?ashby_jid=<uuid>` (Ashby). The board name isn't in the link and can differ from the domain (a company at `example.io` can use the Greenhouse board `exampleinc`).
  - Saved links often point to closed jobs, and to boards a company has left (a Greenhouse board returning 404 after the company moved to Ashby).
  - Some company sites build their job list in JavaScript, so the page's HTML doesn't name the board.
- Job sites (LinkedIn, Indeed and similar) collect other companies' postings. They are not company boards.

## Decisions
- Every live board goes straight onto `watchlist.yml`, so `run` fetches it every time. A board with 0 jobs is watched too, except on SmartRecruiters (ADR 0022).
- `boards.csv` in the personal folder lists only boards the user ruled out, with the reason. Columns: `source`, `board`, `company`, `status`, `reason`, `found_via`, `date`. The only status is `ruled out`. The user edits it by hand; the tool only reads it. Rows with an unknown source, an invalid board name or another status are reported and skipped.
- `python -m jobscouter add-link <links> [--file links.txt]` reads each link:
  - Direct Greenhouse, Lever and Ashby links give the board. The board is fetched: if it exists, it is added to the watchlist. A 404 is reported as gone. Other failures are reported as "couldn't check". Neither is added.
  - Embedded links: board names are guessed from the domain (the `find` guesses, plus the name with `inc` and `hq`). The first board whose jobs include the link's job id is confirmed. Otherwise the first board with jobs is added, and the report says the name was guessed. Greenhouse boards show their display name, so a wrong company stands out. If no board exists, the report says to paste the board link from the company's careers page.
  - Boards already watched, ruled out, or repeated in the same input are skipped. Board names compare without case.
  - Workday career-site links give a Workday board, checked with one list request (ADR 0021).
  - SmartRecruiters links give a SmartRecruiters board, checked with one list request, when `use_smartrecruiters` is on (ADR 0022).
  - Rippling links give a Rippling board, checked with one list request (ADR 0023).
  - Other systems (UKG, iCIMS and similar) and job sites are named in the report and not added. Links with no recognizable board say so.
  - The pasted URL itself is never fetched; only the board APIs are called.
- Editing `watchlist.yml`:
  - Boards are only added, at the end of their source's list. Nothing is removed or reordered. Comments, layout, line endings and a byte-order mark are kept.
  - Flow lists (`[a, b]`, including over several lines) and block lists (`- a`) are supported. A missing source gets a new `source: [board]` line. Names YAML would read as something else (`123`, `true`) are quoted.
  - Before writing, the edited text is parsed again and must equal the old watchlist plus the new boards. If it doesn't, or the file uses a layout the editor doesn't handle (anchors, tags), nothing is written and the error lists the boards to add by hand.
  - The file is written through a temp file and a rename, before the report is printed, so stopping the output can't lose the change.
- `python -m jobscouter scout` fetches every watched board and runs it through the same pay-from-description step and filters as `run`, with no AI pass, counting every posting. It lists each board's jobs, matches, drop counts by rule and up to 5 matching titles, most matches first, and counts boards with no matches. It changes no files. It helps spot boards worth ruling out.

## Consequences
- Links from job sites need one manual step: open the posting and paste the company's own apply link.
- A guessed board can be the wrong company. Its postings show the company name in the viewer, and the user can rule it out.
- More boards make `run` longer and the store larger; both stay small next to the cost of missing a posting.
