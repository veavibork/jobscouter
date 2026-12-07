# 0010. Pay from description: closing the gaps

Date: 2026-12-07
Status: Accepted. Extends ADR 0009.

## Context
After ADR 0009 we measured why the extractor missed pay that LinkedIn's structured field shows is in the text. This used the Kaggle arshkon set, with the script `jobscouter-data/scripts/diagnose_paytext_gaps.py`. Of 36,050 postings with known pay:

- 9,517 never state that pay in the text. They are out of reach, and for our sources the structured field covers them.
- **1,421** wrote pay without `$`: "110k to 140k", "38.00 - 45.00 Hourly", "264,000 USD - 408,250 USD".
- **1,129** had a `$` amount we rejected:
  - Most often, scraped lines had run together: "$20.00 per hourBonus eligible: No". The next line's "Bonus" cancelled real pay.
  - Header-style pay with no pay word: "Cost Accountant | $75k - $95k".
  - Typos that left a range backwards.
  - Units that contradict the amount: "$19.97 - $27.96 per year".
- "Six figures" appeared in 765 postings. In 101 it was the only pay hint. The samples were sales and MLM pitches ("six-figure income potential"), not salaries.

## Decisions
- **Pay without `$`** counts only when all of these hold:
  - a pay word is in the same clause;
  - it has a strong marker: a stated unit, `USD`, a `k` suffix, or a range with both ends at least 10,000;
  - it is not followed by hours, years, months, %, employees, miles, lbs, and similar;
  - it passes the plausibility bounds.

  `401k` and `403k` are never amounts.
- **Run-together lines:** a lowercase-or-digit followed by an uppercase letter with no space ("hourBonus", "$150,000Bonus", "401kSalary") counts as a line break. So do `·` and `*`. A not-pay word on the next line no longer cancels the pay.
- **Salary-sized amounts need no pay word:** a `$` range with both ends at least $10,000, or a single `$`…`k` amount of at least 10k. "deal", "deals", "value" and "valued" join the not-pay words, to keep "average deals are $10k to $50k" out.
- **`k` followed by a capital letter** still counts as `k` ("$120kSanta Barbara").
- **A backwards `$` range keeps its first amount** instead of being dropped ("$20.00 / hour - 3 hour shifts" means $20/hr).
- **When a stated unit makes a `$` amount impossible,** we guess from the size instead and mark the guess. The unit often belongs to the next phrase ("$200,000 - $300,000, monthly production") or is a typo ("$19.97 - $27.96 per year" is read as hourly).
  - **Never guess hourly from a stated month, or from a single stated yearly amount.** Those are benefits and costs: "commuter benefit; $300 per month", "insurance for $106 per month", "up to $300 per year". A yearly *range* can still be read as hourly.
  - Pay without `$` never guesses: an impossible unit means it isn't pay.
  - Measured on the Kaggle set: 4 fewer matches (single-amount typos like "$27.75/Yr"), 18 fewer wrong reads, and 129 fewer junk finds in postings with no listed pay.
- **"Six figures" is not extracted.** The user agreed: in practice it signals MLM-style postings. Users who want those gone can add "six figure" to `description.exclude_any`.

## Evidence
Scored with `jobscouter-data/scripts/score_paytext.py`.

**Postings with known pay and a `$` in the text (25,888):**
- exact match: 81.5% → **83.8%**
- agreement when we find pay: 88.0% → 87.7%
- nothing found: 7.4% → **4.4%**

**Postings with known pay and no `$` (10,162):**
- 558 now match.
- 201 differ, mostly because LinkedIn stored only the top of the range.

**Postings with no known pay and no `$` (false-alarm check):**
- 414 now get pay.
- A hand-checked sample of 40 was all real pay.

**Remaining fixable misses:** 2,550 → 1,096, spread across many small patterns.

**Live probes:** no regressions. ro went from 51 to 53 of 56 US postings with pay, and spotify from 24 to 29 of 34.
