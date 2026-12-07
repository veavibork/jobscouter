# 0009. Pay from description text

Date: 2026-12-07
Status: Accepted

## Context
Many postings put pay only in the description. On six live Lever boards, 85% of US postings had no `salaryRange`, but most had a dollar range in the text (ADR 0008). With `require_listed: true`, those postings were dropped as "pay not listed".

We checked two existing libraries first:
- **pricetag** (PyPI 1.0.1) needs Python 3.13 or newer, and its metadata states no license.
- **salary-parser** (SearchSteward, MIT) has 4 commits and is not on PyPI. It also merges every range into one min and max, has no weekly interval, and converts all pay to yearly.

Neither fits the `Pay` model.

## Decision
A rule-based extractor, `jobscouter.paytext`, runs on every stored posting at filter time, for every source (ADR 0013). It runs **only when the source gave no structured pay**.

- **What counts as pay:** a `$` amount, or a range (`-`, `–`, `--`, `to`, `and`, with optional `k`, `USD`, or a unit after each side). It counts only when a pay word is nearby (salary, pay, compensation, wage, rate, earn, base, range, starting at, and so on) or a unit is stated.
- **What doesn't:** an amount is ignored when a nearby word says it is something else: bonus, sign-on, referral, stipend, relocation, tuition, billion, million, revenue, funding, commission, OTE, differential, 401k, equity, fertility, worth, and so on. "Nearby" means up to 6 words before (same clause) and up to 5 words after (same phrase).
- **Interval:**
  1. A unit right after the amount (`/hr`, `per year`, `annually`, `weekly`...) decides.
  2. Otherwise, a unit word just before it (`Hourly rate:`, `Weekly pay:`) decides, if the amount fits that interval.
  3. Otherwise, it's a guess: under 1,000 means hourly, otherwise yearly. It's marked `interval_guessed`, so the existing ambiguous-guess rules (ADR 0005) apply.
- **Plausibility:** amounts outside these bounds are dropped, because wrong pay is worse than no pay (it can wrongly drop a job):

  | Interval | Bounds |
  |---|---|
  | hour | $7–2,000 |
  | day | $50–20k |
  | week | $200–50k |
  | month | $800–250k |
  | year | $10k–5M |

- **One-sided amounts:**
  - "Up to" / "maximum" gives a max only.
  - "Starting at" / "minimum" / "from" gives a min only.
  - A labelled minimum followed by a labelled maximum becomes one range.
- **Ranges kept:** every range is kept, and the posting passes if any matches (same as ADR 0003). Up to 10 ranges are kept, and the first 200 amounts are checked.
- Every range is USD and labelled `from description`, so the digest shows where it came from.

## Evidence
Scored against the Kaggle LinkedIn postings set (arshkon, CC BY-SA 4.0). It has both description text and LinkedIn's structured salary columns. The scoring script and data live outside this repo (`jobscouter-data/scripts/score_paytext.py`), because the dataset's license and the template-repo rule keep its text out. The repo's tests use made-up strings in the same patterns.

On the 25,888 postings with both a structured salary and a `$` in the text, with the rules in this ADR (ADR 0010 has the current numbers):
- **81.5%:** a found range matches LinkedIn's exactly.
- **9.6%:** we found ranges that share a number with LinkedIn's. Most are pages with several per-location ranges that LinkedIn merged into one.
- **1.5%:** we found something unrelated. In a sample, most were LinkedIn's errors (weekly pay stored as monthly, hourly stored as yearly), not ours.
- **7.4%:** nothing found.

On our own live probes, US postings with pay:

| Board | Before | After | US postings |
|---|---|---|---|
| palantir | 0 | 227 | 238 |
| veeva | 0 | 445 | 446 |
| ro | 1 | 51 | 56 |
| spotify | 1 | 24 | 34 |
| stripe | 0 | 8 | 345 |

Stripe's API descriptions mostly have no pay text at all: only 19 of 345 contain a `$`.

## Consequences
- The run summary shows how many postings got pay from the description.
- Pay without `$`, salary-sized amounts with no pay word, and "six figures" are covered in ADR 0010.
- New edge cases can be fixed by adding a failing test, adjusting the rules, and rerunning the score script to check that nothing got worse.
