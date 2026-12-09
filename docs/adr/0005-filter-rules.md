# 0005. How filters 1-5 decide

Date: 2026-12-07
Status: Accepted

## Context
The original brief ([build history](../build-history.md)) defines five deterministic filters, applied in order. Several cases needed rules that the brief does not spell out. Decisions below were checked against 1,687 live Greenhouse postings from five boards.

## Decisions

### General
- Filters run in the brief's order. A posting is dropped by the first rule it fails, and that rule plus a short reason are recorded.
- Postings that pass but have something uncertain get a **flag** instead of being dropped: `pay not listed`, `pay interval guessed`, `location unclear`, `remote unclear`, `possibly hybrid` (ADR 0017). Flags are recorded on each match. The viewer shows missing pay, the hybrid check, and unknown remote status ("not stated") its own way (ADR 0015); showing other flags is left for the rules engine's highlight rules.
- The same posting appearing twice in one run is dropped as `duplicate`.

### Salary
- Pay is converted to yearly: hour × 2,080, day × 260, week × 52, month × 12.
- A range passes if its **top** (max, or min if there is no max) is at least `min_annual`. A posting passes if **any** USD range passes. A stricter "bottom of range" rule is parked in issue #3.
- No USD range (no pay, or other currencies only): dropped if `require_listed`, otherwise kept and flagged `pay not listed`.
- Guessed intervals (ADR 0003) are trusted when the amount is clearly hourly (under 1,000) or clearly yearly (20,000 or more). In the probe, 39 of 72 kept postings had guesses like "$265,000, guessed yearly"; labeling those was pure noise.
- A guessed range whose top is **between 1,000 and 20,000** is ambiguous: it could be weekly, monthly, or yearly. It is read all three ways. If any reading meets `min_annual`, the posting is kept and flagged `pay interval guessed`, and its yearly pay is recorded as the smallest reading that qualifies. This keeps a vague "$12,000" that is really monthly ($144k) instead of silently dropping it as $12k a year.
- No flag if any confident range also passes.

### Location
- With `remote_only`, a posting must be marked remote. Unknown usually counts as not remote: in the probe, 1,103 postings had unknown remote status and they were almost all office cities.
  - When remote status is unknown but the location says "remote", "work at home" or "work from home" ("United States Work at Home", "Work at Home - Wisconsin"), the posting counts as remote. The country check still applies, so "Work from home - Mexico" is dropped. On 2026-12-08 this covered 60 stored postings, all on Workday; new Workday postings are marked remote at fetch (ADR 0021).
  - Otherwise, when remote status is unknown and the US stands alone in the location, the posting is kept and flagged `remote unclear`. "Alone" means the whole location ("United States", "USA", "US") or one item of a list split on `;`, `|`, `•`, `·` or ` / ` ("San Francisco, CA • New York, NY • United States").
  - A US address still counts as not remote: "Costa Mesa, California, United States", "US-CA-Menlo Park", "United States - Illinois - Abbott Park".
  - On 2026-12-08, 17,746 stored postings had unknown remote status and a US location; 468 matched the exception, 302 of them "United States" alone.
- With `countries: [US]`, the location text is classified:
  - **US**: names the US, a state or state code, or a major US metro. US wins if the text also names other countries ("Remote, Canada; Remote, United States").
  - **Foreign**: names only other countries or regions (EMEA, APAC). Dropped.
  - **Unclear**: neither ("Remote", "Barcelona, Madrid"). Kept and flagged `location unclear`.
- After the location rule, the hybrid and in-office check drops or flags remote postings that ask for office days (ADR 0017).
- Country and state names come from `pycountry`, plus short alias lists for common spellings (UK, NYC, SF).

### Titles and descriptions
- Phrases match whole words, case-insensitive, with any run of whitespace treated as one space.
- A phrase ending in a letter or digit also matches with `s`, `es`, or `ing` added: "engineer" matches "Engineering". "intern" does not match "Internal" or "Internship"; list "internship" separately.
- Title exclude is checked before include.

## Consequences
- Known gaps: "Georgia" the country reads as the US state. Two-letter state codes can collide with country codes ("IN", "DE"). City-only locations outside the metro list are "unclear". Each of these leads to an extra posting to review, never a missed one.
- Smarter title matching (e.g. learning from the user's applied/skipped history) is future work.
