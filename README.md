# jobscouter

[![CI](https://github.com/veavibork/jobscouter/actions/workflows/ci.yml/badge.svg)](https://github.com/veavibork/jobscouter/actions/workflows/ci.yml)

A local tool that collects job postings from companies' public job boards, filters them with your own rules, and lets you review the matches in your browser.

![The viewer, showing made-up postings](docs/images/viewer.png)

*The viewer, with made-up companies and postings.*

## Why I built it

I treated my own job search as a systems problem. My routine was the same every day: search, drop postings with no pay listed, drop roles that didn't fit, then read the rest one by one. The rules were steady enough to write down, so I wrote them down as code and kept my time for the postings worth reading.

## What it does

- **Sources.** It reads the public job board APIs that Greenhouse, Lever and Ashby publish so companies can share their openings. It also reads the public posting endpoints behind Rippling career pages. SmartRecruiters support is off by default; see [ADR 0022](docs/adr/0022-smartrecruiters-source.md) for why. You keep a watchlist of companies; `find` and `add-link` look up a company's board for you.
- **Filters.** Rules run in a fixed order: pay, location, title, description, and a hybrid or in-office check. Every dropped posting records the rule that dropped it. Uncertain cases are kept with a flag (for example "pay not listed" or "remote unclear") instead of being dropped.
- **AI review (optional).** For postings you mark "review me", Claude labels each one `good fit`, `maybe` or `probably skip`, names up to three gaps between the posting and your profile, and gives a short reason. It runs through your own Claude Code sign-in with its tools turned off, and every answer is checked against a schema.
- **Viewer.** A local page in your browser to search, filter and sort matches, read descriptions, and record what you did.
- **Decision tracking.** Your actions (reviewed, will apply, have applied, interviewing, skipped and others) live in a plain CSV file you can open in a spreadsheet. A run only adds rows; it never changes a value you set.

Every match links to the posting on the company's job board, where you apply. The tool only reads. It never applies, messages or submits anything.

## How it works

```mermaid
flowchart LR
    A[Public job board APIs] -->|fetch| B[(Postings store<br/>SQLite)]
    B --> C[Filters<br/>rules, in order]
    C -->|new matches| D[decisions.csv]
    D -->|marked 'review me'| E[AI review<br/>Claude Code]
    E --> D
    D <--> F[Viewer<br/>local browser page]
```

1. **Fetch.** One command fetches every board on your watchlist and saves the postings in a local SQLite store.
2. **Filter.** Rules decide first. Each posting is kept, kept with a flag, or dropped with a recorded reason.
3. **AI review.** By default, only the postings you mark go to Claude, so you control what it sees and what it costs. A setting can turn it on for every new match.
4. **View and decide.** The viewer reads the store and the decisions file. Nothing overwrites a value you set by hand.

Design decisions, with the measurements behind them, are in the [decision records](docs/adr/README.md).

## Lessons learned

**Filters fail quietly.** A filter that drops a good posting gives no error; the posting just never shows up. Because every drop records its reason, I could count drops by rule and read samples. One rule stood out: postings with no remote field were treated as not remote. That was right for most of them, which named office cities. But among 17,746 stored postings with unknown remote status and a US location, 468 listed only the United States. Those now stay in, flagged "remote unclear", so I decide instead of the rule ([ADR 0005](docs/adr/0005-filter-rules.md)). Another rule now also reads "work from home" in a location as remote.

**Calibrate the AI against your own decisions before trusting it.** Before relying on the AI review, I ran it on 18 postings I had already decided by hand: 8 I applied to and 10 I skipped. Both models found my real reasons for skipping, but my first profile listed those gaps as stretches, so the models still called some of those postings a fit. Splitting the profile into deal-breakers and stretches fixed most of that:

| Model | Profile version | Agreed (of 18) | Agreed, counting `maybe` |
| --- | --- | --- | --- |
| Haiku | first | 12 | 14 |
| Sonnet | first | 13 | 16 |
| Haiku | deal-breakers split out | 13 | 17 |
| Sonnet | deal-breakers split out | 14 | 16 |

The profile moved the results more than the model did, so the default stays on the smaller model ([ADR 0014](docs/adr/0014-ai-pass-through-claude-code.md)).

**Pay data is messy.** Structured pay fields are often empty: 66% of postings on five Greenhouse boards had none, and 85% of US postings on six Lever boards had none. Most of those still state pay in the description text, so a rule-based extractor reads it there. I scored the extractor against 36,050 postings from a public Kaggle dataset that has both the text and a structured salary: it matches exactly 83.8% of the time and finds nothing 4.4% of the time. Amounts near words like "bonus", "401k" or "funding" are ignored, because wrong pay is worse than no pay: it can drop a good job ([ADR 0009](docs/adr/0009-pay-from-description.md), [ADR 0010](docs/adr/0010-pay-text-gaps.md)).

**Private by design.** The repository holds code and example config only. Each user's filters, watchlist, profile, postings and decisions live in a `local/` folder that git ignores, and the tool never asks for a name, email or token. That kept me honest while building in public: my own search data was never one `git add` away from being published ([ADR 0012](docs/adr/0012-local-only-manual-runs.md)).

## How I built it

I built this by directing Claude Code: I set the goals, the rules and the review standards, and I approved every change before it merged. Every design choice has a [decision record](docs/adr/README.md) that states the decision and the facts behind it. Every change goes through a pull request, and CI runs lint and the full test suite on each one: 1,321 tests, all offline, using saved responses from the real job boards.

## Setup

Needs Python 3.12 or newer.

```sh
git clone https://github.com/veavibork/jobscouter.git
cd jobscouter
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
```

1. **Create your personal folder.** `python -m jobscouter init` copies the example config into `local/config/`.
2. **Edit your rules.** In `local/config/filters.yml`, set your pay minimum, location and title words. In `local/config/watchlist.yml`, list the companies to watch. `python -m jobscouter find "Company name"` looks up a company's board name.
3. **Run.** `python -m jobscouter run` fetches, filters, and adds new matches to `local/decisions.csv`.
4. **Review.** `python -m jobscouter view` opens the viewer in your browser. It also has **Get jobs** and **Review jobs** buttons.

The example config runs as-is against three public boards, so you can try it before editing anything.

**AI review.** This needs [Claude Code](https://claude.com/claude-code) installed and signed in, with `claude` on your PATH. It uses your Claude plan; there is no API key. Optionally, write a short `local/profile.md` about your background and what you want. Mark postings "review me" in the viewer, then click **Review jobs** or run `python -m jobscouter review`.

## Respectful use

- It reads only public endpoints that need no login. Boards are fetched once per run, and runs start by hand; nothing is scheduled.
- Retries are limited: two retries with short waits, and a source's `Retry-After` is honored up to two minutes. If it asks for longer, that board is skipped for the run.
- For Rippling, job details are fetched only for postings that pass the title and location rules, and a stored copy is reused when there is one.
- Posting text is treated as untrusted input. It is validated, escaped before it reaches the viewer or the CSV, and passed to the AI review as data, not instructions.

## Limits and what's next

- US job seekers only, and pay in USD.
- You need to know which companies to watch. The tool can suggest new boards from a public Kaggle dataset and from Cargo's GTM job board, but it does not search the whole web.
- The same job posted on several boards shows up more than once ([issue #14](https://github.com/veavibork/jobscouter/issues/14)).
- Next: measure the AI review's token use before recommending it for every run, sort the viewer by company and title ([issue #59](https://github.com/veavibork/jobscouter/issues/59)), and compare Sonnet with Haiku on more postings ([issue #21](https://github.com/veavibork/jobscouter/issues/21)).

## More

- [Decision records](docs/adr/README.md): the design decisions and the facts behind them.
- [Build history](docs/build-history.md): the original brief the project was built from.

## License

[MIT](LICENSE)
