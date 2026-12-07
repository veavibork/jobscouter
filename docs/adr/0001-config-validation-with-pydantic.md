# 0001. Validate config with pydantic

Date: 2026-12-07
Status: Accepted

## Context
Users edit `filters.yml` and `watchlist.yml` by hand, in their personal folder `local/config/` (ADR 0012). A typo should fail loudly with a clear message, not silently disable a filter. Watchlist slugs are inserted into request URLs, so they must be restricted to safe characters.

## Options
1. **Hand-written checks on dataclasses (stdlib only).** No dependency. But we would write and maintain our own type coercion, nested error paths, and "unknown key" detection.
2. **jsonschema plus dataclasses.** Schema is a standard format. But the schema and the dataclasses describe the same thing twice and can drift.
3. **pydantic v2.** One model gives types, validation, unknown-key rejection (`extra="forbid"`), and all errors at once with a path to each. Widely used and maintained. Adds one dependency with a compiled core.

## Decision
Use pydantic v2 for config only. `Posting` stays a stdlib frozen dataclass, because sources build it in code and it needs no parsing.

## Consequences
- Config errors list every problem in one run, each with its key path.
- pydantic is a runtime dependency. Pinned to `<3` to avoid a surprise major upgrade.
