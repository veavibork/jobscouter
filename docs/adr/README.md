# Architecture decision records

Each record states the current decision and the facts behind it.

| ADR | Decision |
|---|---|
| [0001](0001-config-validation-with-pydantic.md) | Validate config with pydantic |
| [0002](0002-http-client-requests.md) | Use requests as the HTTP client |
| [0003](0003-greenhouse-pay-ranges.md) | Reading Greenhouse pay ranges |
| [0004](0004-us-only.md) | Support US job seekers only |
| [0005](0005-filter-rules.md) | How filters 1-5 decide |
| [0006](0006-state-and-run-order.md) | State files and run order |
| 0007 | Not used. It covered scheduled runs on GitHub Actions, which the tool no longer has (ADR 0012). |
| [0008](0008-lever-source.md) | Lever source |
| [0009](0009-pay-from-description.md) | Pay from description text |
| [0010](0010-pay-text-gaps.md) | Pay from description: closing the gaps |
| [0011](0011-ashby-and-posting-dates.md) | Ashby source, posting dates, and last-seen tracking |
| [0012](0012-local-only-manual-runs.md) | Local-only, manual runs, with the AI pass through Claude Code |
| [0013](0013-postings-store-and-decisions-file.md) | Postings store and decisions file |
| [0014](0014-ai-pass-through-claude-code.md) | The AI pass through Claude Code |
| [0015](0015-html-viewer.md) | The HTML viewer |
| [0016](0016-finding-boards.md) | Finding a company's job board |
| [0017](0017-hybrid-and-in-office-check.md) | The hybrid and in-office check |
| [0018](0018-description-text.md) | Description text format |
| [0019](0019-board-list-and-job-links.md) | Adding boards from job links, and the ruled-out list |
| [0020](0020-boards-from-kaggle.md) | New boards from the Kaggle job-listings dataset |
| 0021 | Not used. It covered Workday career sites, removed because their job data sits behind a bot check (ADR 0002). |
| [0022](0022-smartrecruiters-source.md) | SmartRecruiters as a source |
| [0023](0023-rippling-source.md) | Rippling as a source |
| [0024](0024-boards-from-cargo.md) | New boards from Cargo's GTM engineer job board |
