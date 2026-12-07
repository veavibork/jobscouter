# CLAUDE.md — jobscouter

## Communication
- Use plain language. Short sentences. Define a term the first time you use it.
- Act like a senior mentor. When there is a choice, give the options with pros and cons, then a pick.
- Never guess. If you have not checked something against a live endpoint or the docs, say "I haven't verified that."
- Before you code against a source, probe its real endpoint once and save the response as a test fixture.

## Code style
- Python 3.12. Standard library first; check for an existing library before writing your own.
- One-line comments only. No rationale in comments. Put decisions in `docs/adr/NNNN-title.md`.
- Deterministic beats inference. Use rules first; the AI pass only handles what rules can't decide.
- Structured beats free text. Every source maps to one `Posting` dataclass.
- Turn repeated manual work into a script.

## Testing
- Every behavior has a test. Tests run offline: fake HTTP (`responses`), saved fixtures, no keys.
- Write a failing test before every fix.
- Run the full suite before calling anything done.

## Workflow
- Never commit to `main`. Use a branch and a pull request for every change.
- Do a code and security review of your own diff before opening the PR.
- CI must pass. A human approves every merge. CodeRabbit runs on demand ("Trigger review" on the PR) once the project stabilizes.
- Small commits with clear messages.

## Secrets and data
- Secrets come from environment variables only. Commit `.env.example`, never `.env`.
- Never print or log a key, token, or secret.
- Treat every job board response as untrusted input. Validate it. Escape it before it goes into an Issue body.
- The template repo holds code and example config only. No real user's filters, results, or contact info ever go in it.

## Writing to systems
- The tool only reads job boards. It never applies, messages, or submits anything.
- The only writes are to the user's own private repo: state files and one GitHub Issue per run.
- Never overwrite a value the user set by hand (for example, a posting they marked "applied") without flagging it.
