import csv

import pytest

from jobscouter.cycle import close_issues, collect_decisions, publish
from jobscouter.digest import parse_checks, render
from jobscouter.filters import Flag, Match
from jobscouter.posting import Pay, PayInterval, Posting
from jobscouter.state import State

TODAY = "2026-12-07"


class FakeGitHub:
    def __init__(self) -> None:
        self.issues: dict[int, dict] = {}
        self.next_number = 1
        self.list_calls: list[tuple[str, str | None]] = []

    def add(
        self, body: str, state: str = "open", title: str = "jobscouter: 1 new (2026-12-06)"
    ) -> int:
        n = self.next_number
        self.next_number += 1
        self.issues[n] = {"number": n, "title": title, "body": body, "state": state}
        return n

    def list_digest_issues(self, state: str, since: str | None = None) -> list[dict]:
        self.list_calls.append((state, since))
        return [dict(i) for i in self.issues.values() if i["state"] == state]

    def create_issue(self, title: str, body: str) -> int:
        return self.add(body, title=title)

    def close_issue(self, number: int) -> None:
        self.issues[number]["state"] = "closed"


def match(n: int, best: float | None = 120000, flags=()) -> Match:
    p = Posting(
        source="greenhouse",
        source_id=str(n),
        company="Example Co",
        title=f"Analyst {n}",
        url=f"https://example.com/jobs/{n}",
        location="Remote, US",
        remote=True,
        description="",
        pay=(Pay(100000, 120000, "USD", PayInterval.YEAR),) if best else (),
    )
    return Match(p, tuple(flags), best)


def digest_body(*ns: int, ticks: dict[int, str] | None = None) -> str:
    _, body = render([match(n) for n in ns], "2026-12-06", attention=[], max_items=50)
    for n, kind in (ticks or {}).items():
        marker = f"{kind} <!-- jobscouter:{kind}:greenhouse:{n} -->"
        body = body.replace(f"- [ ] {marker}", f"- [x] {marker}")
    return body


@pytest.fixture
def state(tmp_path) -> State:
    s = State.load(tmp_path)
    s.mark_seen([match(n).posting for n in range(1, 6)], "2026-12-06")
    return s


def test_ticks_in_open_issue_become_decisions(state):
    gh = FakeGitHub()
    number = gh.add(digest_body(1, 2, 3, ticks={1: "applied", 2: "skip"}))
    to_close = collect_decisions(gh, state, TODAY)
    assert to_close == [number]
    assert state.decisions["greenhouse:1"]["decision"] == "applied"
    assert state.decisions["greenhouse:2"]["decision"] == "skipped"
    assert state.decisions["greenhouse:1"]["title"] == "Analyst 1"
    assert "greenhouse:3" not in state.decisions
    assert number in state.processed_issues


def test_closed_issue_not_yet_processed_is_recovered(state):
    gh = FakeGitHub()
    gh.add(digest_body(1, ticks={1: "applied"}), state="closed")
    assert collect_decisions(gh, state, TODAY) == []
    assert state.decisions["greenhouse:1"]["decision"] == "applied"


def test_closed_issue_already_processed_is_ignored(state):
    gh = FakeGitHub()
    number = gh.add(digest_body(1, ticks={1: "skip"}), state="closed")
    state.processed_issues.append(number)
    state.decisions["greenhouse:1"] = {"decision": "applied"}
    collect_decisions(gh, state, TODAY)
    assert state.decisions["greenhouse:1"]["decision"] == "applied"
    assert state.attention == []


def test_closed_lookback_window(state):
    gh = FakeGitHub()
    collect_decisions(gh, state, TODAY, lookback_days=14)
    assert ("closed", "2026-11-23T00:00:00Z") in gh.list_calls


def test_conflicts_are_flagged_not_overwritten(state):
    gh = FakeGitHub()
    state.decisions["greenhouse:1"] = {"decision": "applied", "title": "Analyst 1"}
    gh.add(digest_body(1, ticks={1: "skip"}))
    collect_decisions(gh, state, TODAY)
    assert state.decisions["greenhouse:1"]["decision"] == "applied"
    assert len(state.attention) == 1


def test_publish_creates_issue_writes_csv_and_marks_seen(state, tmp_path):
    gh = FakeGitHub()
    results = tmp_path / "results" / "latest.csv"
    number = publish(gh, state, [match(10), match(11)], TODAY, max_items=50, results_path=results)
    issue = gh.issues[number]
    assert issue["title"] == "jobscouter: 2 new (2026-12-07)"
    assert set(parse_checks(issue["body"].replace("[ ]", "[x]"))) == {
        "greenhouse:10",
        "greenhouse:11",
    }
    assert {"greenhouse:10", "greenhouse:11"} <= set(state.seen)
    assert len(list(csv.DictReader(results.open(encoding="utf-8")))) == 2


def test_publish_with_no_matches_makes_no_issue_but_writes_empty_csv(state, tmp_path):
    gh = FakeGitHub()
    results = tmp_path / "latest.csv"
    assert publish(gh, state, [], TODAY, max_items=50, results_path=results) is None
    assert gh.issues == {}
    assert results.read_text(encoding="utf-8").startswith("uid,")


def test_attention_is_shown_once_then_cleared(state, tmp_path):
    gh = FakeGitHub()
    state.attention.append({"uid": "greenhouse:1", "title": "Analyst 1", "message": "both boxes"})
    number = publish(gh, state, [match(10)], TODAY, max_items=50, results_path=tmp_path / "x.csv")
    assert "Needs your attention" in gh.issues[number]["body"]
    assert state.attention == []


def test_attention_waits_when_there_is_no_issue(state, tmp_path):
    gh = FakeGitHub()
    state.attention.append({"uid": "greenhouse:1", "title": "Analyst 1", "message": "both boxes"})
    publish(gh, state, [], TODAY, max_items=50, results_path=tmp_path / "x.csv")
    assert len(state.attention) == 1


def test_flagged_matches_publish(state, tmp_path):
    gh = FakeGitHub()
    item = match(12, best=None, flags=(Flag.PAY_NOT_LISTED,))
    number = publish(gh, state, [item], TODAY, max_items=50, results_path=tmp_path / "x.csv")
    assert "pay not listed" in gh.issues[number]["body"]


def test_close_issues(state):
    gh = FakeGitHub()
    a, b = gh.add("x"), gh.add("y")
    close_issues(gh, [a, b])
    assert gh.issues[a]["state"] == gh.issues[b]["state"] == "closed"


def test_full_cycle_twice(state, tmp_path):
    gh = FakeGitHub()
    results = tmp_path / "latest.csv"
    first = publish(gh, state, [match(20), match(21)], TODAY, max_items=50, results_path=results)
    marker = "applied <!-- jobscouter:applied:greenhouse:20 -->"
    gh.issues[first]["body"] = gh.issues[first]["body"].replace(
        f"- [ ] {marker}", f"- [x] {marker}"
    )
    to_close = collect_decisions(gh, state, "2026-12-08")
    close_issues(gh, to_close)
    assert state.decisions["greenhouse:20"]["decision"] == "applied"
    assert gh.issues[first]["state"] == "closed"
    assert {"greenhouse:20", "greenhouse:21"} <= state.known_uids()
