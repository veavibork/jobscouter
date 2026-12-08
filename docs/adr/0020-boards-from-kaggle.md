# 0020. New boards from the Kaggle job-listings dataset

Date: 2026-12-08
Status: Accepted

## Context
- The Kaggle dataset `chandranshbinjola/job-listings` lists open jobs with their apply links. It is meant to update daily; on 2026-12-08 it was at version 72, last updated 2026-12-05.
- Probes on 2026-12-08:
  - `GET https://www.kaggle.com/api/v1/datasets/view/chandranshbinjola/job-listings` returns the dataset's details as JSON, with no sign-in. `currentVersionNumber` is the version.
  - `GET https://www.kaggle.com/api/v1/datasets/download/chandranshbinjola/job-listings/jobs.parquet` redirects (302) to a signed Google Cloud Storage link for that one file, with no sign-in. The file is 652 MB.
  - Kaggle has no way to ask for some rows only. Columns can be fetched alone, but the link and title columns are 70% of the file, so it saves little.
- The license: the compilation and derived fields are CC BY 4.0; job titles, company names and links belong to the employers. The tool keeps only board names.
- About 490,000 rows with source `shard` use links like `jobs.lever.co/<board>/job/<12 hex characters>`. No real Greenhouse, Lever or Ashby job link has that shape, the same six titles repeat across unrelated companies, and the probed links return 404. Their board names are real, but their titles say nothing about the board. A live check of the 670 boards found only through these rows gave 6 with a current match.
- The first pass over real rows found 271 new boards, which gave 141 of the user's 213 matches.

## Decisions
- `watchlist.yml` has `kaggle: true|false` (default `false`). When `true`, `run` looks for new boards before it fetches. `run --dry-run` skips it.
- Each run asks for the dataset's details. If its version is the one in `state/kaggle.json`, nothing else happens.
- Otherwise `run` downloads `jobs.parquet` to `kaggle/jobs.parquet` in the personal folder and reads it:
  - Rows whose link has the made-up shape are skipped.
  - A board is a candidate when it has an open posting (no `closed_at`) on Greenhouse, Lever, Ashby, Workday, SmartRecruiters or Rippling that passes the user's title filters and location filter (`remote_only`; `countries`, matched to the row's country name). Pay and description filters are not applied; the dataset's pay is sparse.
  - Known aggregators posting on a board system (Jobgether on Lever) are skipped.
- Candidates not already watched or ruled out are checked live, as `add-link` does, and added to `watchlist.yml` the same way. Boards that are gone or can't be checked are not added; the next new version tries them again.
- The new version is saved in `state/kaggle.json` only after the watchlist is saved. The download is deleted after reading, whatever happened.
- Any failure (network, a changed file, a full disk, pyarrow not installed) is listed under Problems; the run goes on with the boards already watched.
- Reading Parquet needs `pyarrow`, an optional install: `pip install -e ".[kaggle]"`. The check comes before the download.
- Safety: no shell; the download is capped at 2 GB and written through a temp file and a rename. Board names must pass the board-name pattern. Titles from the file are only matched, never shown.
- With `--progress`, the steps show in the viewer: checking Kaggle, the download in MB, reading the file, and each new board checked.
- No Kaggle account or CLI is used; the public download needs neither.

## Consequences
- A run with a new version takes several minutes longer: the download, about 2 minutes of reading, and a live check of each new board.
- A board found only through made-up rows is missed until a real row lists it.
- If the dataset changes its columns, the run reports it and goes on.
