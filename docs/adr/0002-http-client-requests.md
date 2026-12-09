# 0002. Use requests as the HTTP client

Date: 2026-12-07
Status: Accepted

## Context
The original brief ([build history](../build-history.md)) says to pick `httpx` or `requests`. CLAUDE.md requires tests to fake HTTP with the `responses` library.

## Options
1. **requests.** Mature, widely known, simple sync API. `responses` is built for it.
2. **httpx.** Modern, supports async and HTTP/2. But `responses` does not mock it; we would need `respx` or `pytest-httpx` instead, which breaks the CLAUDE.md testing rule.

## Decision
Use `requests`. The tool makes one call per board each time the user runs it, so async and HTTP/2 add nothing.

## Consequences
- Tests use `responses` as CLAUDE.md requires.
- If we ever need concurrency across many boards, a thread pool over `requests.Session` is enough before reconsidering this.
