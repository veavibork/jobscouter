"""One digest cycle: read last digests' ticks, publish today's digest, close old digests."""

from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Protocol

from jobscouter.digest import parse_checks, render, write_csv
from jobscouter.filters import Match
from jobscouter.state import State

LOOKBACK_DAYS = 14


class IssueClient(Protocol):
    def list_digest_issues(self, state: str, since: str | None = None) -> list[dict]: ...
    def create_issue(self, title: str, body: str) -> int: ...
    def close_issue(self, number: int) -> None: ...


def collect_decisions(
    gh: IssueClient, state: State, today: str, lookback_days: int = LOOKBACK_DAYS
) -> list[int]:
    since = (date.fromisoformat(today) - timedelta(days=lookback_days)).isoformat() + "T00:00:00Z"
    open_issues = gh.list_digest_issues("open")
    recovered = [
        i for i in gh.list_digest_issues("closed", since=since)
        if i["number"] not in state.processed_issues
    ]  # fmt: skip
    for issue in sorted(open_issues + recovered, key=lambda i: i["number"]):
        for uid, ticked in parse_checks(issue.get("body") or "").items():
            state.record(uid, ticked, today, issue["number"])
        state.processed_issues.append(issue["number"])
    return [i["number"] for i in open_issues]


def publish(
    gh: IssueClient,
    state: State,
    matches: Sequence[Match],
    today: str,
    max_items: int,
    results_path: Path,
) -> int | None:
    write_csv(matches, results_path)
    state.mark_seen((m.posting for m in matches), today)
    if not matches:
        return None
    title, body = render(matches, today, state.attention, max_items)
    number = gh.create_issue(title, body)
    state.attention.clear()
    return number


def close_issues(gh: IssueClient, numbers: Sequence[int]) -> None:
    for number in numbers:
        gh.close_issue(number)
