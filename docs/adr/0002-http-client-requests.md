# 0002. Use requests as the HTTP client

Date: 2026-12-07
Status: Accepted

## Context
The original brief ([build history](../build-history.md)) says to pick `httpx` or `requests`. CLAUDE.md requires tests to fake HTTP with the `responses` library.

Some sites put a bot check in front of their data. On 2026-12-08, Workday career sites answered a plain request with a Cloudflare challenge: HTTP 429 with the header `Cf-Mitigated: challenge`, an HTML page, and no `Retry-After` (saved as `tests/fixtures/cloudflare_challenge.json`). Retrying a challenge can't succeed and only adds to the pressure.

## Options
1. **requests.** Mature, widely known, simple sync API. `responses` is built for it.
2. **httpx.** Modern, supports async and HTTP/2. But `responses` does not mock it; we would need `respx` or `pytest-httpx` instead, which breaks the CLAUDE.md testing rule.

## Decision
Use `requests`. The tool makes one call per board each time the user runs it, so async and HTTP/2 add nothing.

- Every request says `User-Agent: jobscouter`. There is no setting to send another identity.
- A bot check stops a source at once. Any answer with `Cf-Mitigated: challenge` counts, whatever its status. It is not retried, the source's other boards are skipped for the rest of the run, and the run summary says "N boards skipped after a bot check". Other sources carry on.

## Consequences
- Tests use `responses` as CLAUDE.md requires.
- If we ever need concurrency across many boards, a thread pool over `requests.Session` is enough before reconsidering this.
