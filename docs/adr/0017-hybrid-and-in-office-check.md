# 0017. The hybrid and in-office check

Date: 2026-12-07
Status: Accepted

## Context
- Boards mark some postings remote even though the description asks for office days, for example "a hybrid role requiring a minimum of 3 days per week in our San Francisco office".
- Many descriptions use office words without asking for office days: "hybrid cloud", company-wide paragraphs about hybrid work, "team onsites", "welcome to visit our offices".
- Some requirements apply only to some people: "candidates within commuting distance of our NYC office are expected to be onsite 3 days a week".
- Measured on 1,458 remote postings from 43 boards (2026-12-07).

## Decisions
- The check runs right after the location rule, only when `remote_only` is on. It reads the location text and the description one sentence at a time.
- A sentence with a negation (not, no, never, isn't, aren't, without, disregard) is skipped.
- **Strong** (the posting is dropped as `hybrid`, with reason `not fully remote: <sentence>`):
  - must, requires or required, plus within commuting distance;
  - a number of days a week, plus an office word (office, on-site, in-office, in-person, hub, come in);
  - "this role is hybrid", "hybrid role", or "the position is on-site / in-office / in-person / office-based";
  - location text that says hybrid, on-site or in-office and not remote.
- **Weak** (the posting is kept and flagged `possibly hybrid`):
  - any strong sentence that also has a condition: if, within commuting distance, local to, who live, those who, preference, ideally, optional, encouraged, welcome, open to;
  - must, required to, or willing to relocate;
  - location text that says hybrid or on-site and also remote.
- The word "hybrid" alone is not a hit. In the measurement it caused 375 of 387 weak hits, almost all company-wide wording.
- The strongest sentence wins. Its text is the evidence, cleaned with `plain_line` and cut to 200 characters.
- The viewer runs the same check on each row. It shows `possibly hybrid` or `hybrid or office` as the row's arrangement, with the sentence when hovered (ADR 0015).

## Consequences
- Result of the measurement: 9 strong hits, all correct when reviewed by hand, and 13 weak hits. With the user's filters, 2 postings were dropped and none of the kept ones were flagged.
- A real requirement worded vaguely, with no days, office or commuting distance, is missed.
- A posting that offers remote work in the US as well as hybrid in some cities is kept, with no flag.
