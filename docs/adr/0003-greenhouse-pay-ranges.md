# 0003. Reading Greenhouse pay ranges

Date: 2026-12-07
Status: Accepted

## Context
A live probe of five boards (GitLab, Stripe, Airbnb, Figma, Datadog; 1,687 postings) on 2026-12-07 found:

- `pay_input_ranges` has `min_cents`, `max_cents`, `currency_type`, `title`, `blurb`. **There is no interval field.** The interval appears only in the free-text `title`, e.g. "Hourly Base Pay Range:", "Mexico Monthly Pay Range", "Annual Base Salary Range:".
- 101 ranges have titles with no interval clue ("Pay Range", "Internship"). Some are clearly hourly (e.g. $48).
- A posting can have several ranges. Employers often list one per geographic zone.
- Airbnb sometimes repeats the identical range several times on one posting. Its public page shows the same repeats, so this is upstream data, not an API quirk.
- The `blurb` is employer boilerplate and is not reliable: one Airbnb blurb says "hourly rate" next to a $212,000 range.
- 66% of postings had no structured pay. Stripe had none at all; it puts pay in the description text.

## Options for the interval
1. Title keywords only. Vague titles get no interval and are treated as "no pay".
2. **Title keywords, then amount as a fallback.** Vague title and amount under 1,000 means hourly; otherwise yearly. Mark the result as guessed.
3. Ask the AI pass. Breaks "rules first", and the AI pass is off by default.

## Options for multiple ranges
1. Keep only the first range. Can lose the range in the user's currency.
2. **Keep all ranges.** The salary filter passes a posting if any range matches.

## Decision
- Interval: option 2. Keyword order is hour, day, week, month, year. "salary" counts as year. The `blurb` is ignored.
- Ranges: option 2. Each `Pay` keeps its `title` as `label` so the user can see the zone. Exact duplicates (same min, max, currency, label) are dropped.
- The `blurb` is not stored.
- When a posting has no `pay_input_ranges`, pay is read from its description (ADRs 0009 and 0010).

## Consequences
- A guessed interval can be wrong for monthly pay with a vague title, or for currencies where hourly pay exceeds 1,000 (e.g. JPY). `Pay.interval_guessed` records this, and filtering turns it into a flag (ADR 0005).
- Boards like Stripe put little pay in the API's description text (ADR 0009), so with `require_listed: true` they produce few matches.
