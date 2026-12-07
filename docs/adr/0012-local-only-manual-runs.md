# 0012. Local-only, manual runs, with the AI pass through Claude Code

Date: 2026-12-07
Status: Accepted. Replaces ADR 0006 (state and Issue digest) and ADR 0007 (daily workflow).

## Context
The original plan was a daily GitHub Action. It fetched postings, opened one Issue per run, read the user's ticked boxes, and committed state to a private repo. Three things changed that plan.

- **The AI pass.** GitHub Models was retired on 2026-07-30. The user wants the first version of the AI pass to use their Claude subscription, not a paid API key.
  - Anthropic's terms say subscription sign-in is for "ordinary use of Claude Code and other native Anthropic applications". Developers' own code must use an API key. So our Python code cannot call Claude with a subscription token directly.
  - A subscription token can run Claude Code inside GitHub Actions (`claude setup-token` and `claude-code-action`). But no official text says whether unattended scheduled runs count as ordinary use.
  - Running the user's own, unmodified Claude Code on their own computer is plainly ordinary use.
- **Run time.** A dry run of 17 real boards (5,383 postings) took about 9 seconds. A manual run costs the user almost no waiting.
- **Forgotten runs.** A schedule keeps running on weekends, and after the user has found a job and forgotten the tool. The user wants nothing to run unless they start it.

## Decisions
### Runs are local and manual
- One command on the user's computer does the whole run: fetch, filter, AI pass, then write the outputs.
- No schedule. The future HTML page (issue #9) gets a "run now" button that starts the same command.
- No GitHub integration in the run: no Issues, no reading ticked boxes, no committing state, and no Actions workflow for the run.

### Delete the GitHub code
- Delete the Issue digest, the code that reads ticked boxes, the GitHub API client, the public-repo guard and `daily.yml`.
- They stay in git history if they're ever needed again.
- `ci.yml` stays. It tests pull requests to this repo.

### All personal data lives in one git-ignored folder
- The user's folder is a copy of the public template. If real config, results or decisions sat in tracked files, one `git push` would publish them.
- Everything personal goes in a single folder that git ignores: watchlist, filters, state, results, the digest and decisions.
- A test checks that the folder is ignored.
- The tracked `config/` folder keeps the neutral examples only.

### Outputs and decisions
- Each run writes a readable digest file and the results CSV into the personal folder.
- Decisions move from Issue checkboxes to a local file the user edits. It has an `action` column with the HTML page's values: open, will apply, have applied, interviewing, was rejected, skipped and closed.
- The next run reads that file. A value the user set by hand is never overwritten without a flag.
- Details of the file format will come in a later ADR.

### AI pass
- The run calls the user's installed Claude Code in headless mode (`claude -p`), signed in with their own account.
- It is still off by default, and it only sees postings that passed the rules.
- Its answer is a label with a one-line reason. It never drops a posting; at most it moves one to a "probably skip" section.
- Prompt-injection guard:
  - Claude runs with its tools turned off, so a posting's text cannot make it run commands or touch files.
  - Its answer must match a JSON schema, and Python validates it again before use.
- The template's users each sign in with their own account. No credentials are stored or passed by this tool.
- If the user later wants the AI pass to run without them, the swap is an API key through the Anthropic SDK. Only the call to Claude changes.

## Consequences
- No GitHub account, token or Actions minutes are needed to use the tool.
- The tool runs only while the user's computer is on and they start it.
- Losing the personal folder loses state. Back it up like any personal file. Git history no longer does this.
- `GITHUB_TOKEN` is no longer read. The `github-models`, `gemini` and `openai-compatible` AI providers are dropped from the plan.
