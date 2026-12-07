# 0012. Local-only, manual runs, with the AI pass through Claude Code

Date: 2026-12-07
Status: Accepted

## Context
- **The AI pass.** GitHub Models was retired on 2026-07-30. The user wants the first version of the AI pass to use their Claude subscription, not a paid API key.
  - Anthropic's terms say subscription sign-in is for "ordinary use of Claude Code and other native Anthropic applications". Developers' own code must use an API key. So our Python code cannot call Claude with a subscription token directly.
  - A subscription token can run Claude Code inside GitHub Actions (`claude setup-token` and `claude-code-action`). But no official text says whether unattended scheduled runs count as ordinary use.
  - Running the user's own, unmodified Claude Code on their own computer is plainly ordinary use.
- **Run time.** A run of 17 real boards (5,383 postings) took 9 to 19 seconds. A manual run costs the user almost no waiting.
- **Forgotten runs.** A schedule keeps running on weekends, and after the user has found a job and forgotten the tool. The user wants nothing to run unless they start it.

## Decisions
### Runs are local and manual
- One command on the user's computer does the whole run (ADR 0006).
- There is no schedule and no run workflow. The future HTML page (issue #9) gets a "run now" button that starts the same command.
- The tool has no GitHub integration and reads no GitHub token. `ci.yml` only tests pull requests to this repo.

### All personal data lives in one git-ignored folder
- The user's folder is a copy of the public template. If real config, results or decisions sat in tracked files, one `git push` would publish them.
- Everything personal goes in `local/`, which git ignores. A test checks this with `git check-ignore`.
- The tracked `config/` folder holds the neutral examples only.

### The user's decisions
- Decisions live in `local/decisions.csv`, which the user edits. Its `action` column has the HTML page's values: open, review me, reviewed, will apply, have applied, interviewing, was rejected, skipped and closed.
- A run only appends rows. The viewer changes a row's action only when the user picks one (ADR 0015). Neither overwrites a value the user set by hand without telling them (ADR 0013).

### AI pass
- The only provider is `claude-code`: the run calls the user's installed Claude Code in headless mode (`claude -p`), signed in with their own account. How it is called and checked is in ADR 0014.
- It only sees postings that passed the rules. `python -m jobscouter review` labels the rows the user marked `review me`. Labeling every new match on each run is an option, off by default.
- Its answer is a label with a one-line reason. It never drops a posting; at most it moves one to a "probably skip" section.
- Prompt-injection guard:
  - Claude runs with its tools turned off, so a posting's text cannot make it run commands or touch files.
  - Its answer must match a JSON schema, and Python validates it again before use.
- The template's users each sign in with their own account. This tool stores and passes no credentials.
- If the user later wants the AI pass to run without them, the swap is an API key through the Anthropic SDK. Only the call to Claude changes.

## Consequences
- No GitHub account, token or Actions minutes are needed to use the tool.
- The tool runs only while the user's computer is on and they start it.
- Losing `local/` loses state. Back it up like any personal file.
