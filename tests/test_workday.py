import json
import logging
import re
from datetime import date
from pathlib import Path

import pytest
import requests
import responses

from jobscouter.cli import main
from jobscouter.config import load_config
from jobscouter.filters import wanted_check
from jobscouter.sources import BoardNotFound, SourceError, workday
from jobscouter.sources._fetch import RateLimited
from jobscouter.sources.workday import LIST_URL, fetch, parse_board

FIXTURES = Path(__file__).parent / "fixtures" / "workday"
REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"
LIST = json.loads((FIXTURES / "jobs_list.json").read_text(encoding="utf-8"))
LIST_US = json.loads((FIXTURES / "jobs_list_us.json").read_text(encoding="utf-8"))
DETAIL = json.loads((FIXTURES / "job_detail.json").read_text(encoding="utf-8"))
DETAIL_US = json.loads((FIXTURES / "job_detail_us.json").read_text(encoding="utf-8"))
BOARD = "acme.wd5/Ext"
URL = LIST_URL.format(company="acme", server="wd5", site="Ext")
DETAILS = re.compile(re.escape("https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Ext/job/") + ".*")
TODAY = date(2026, 12, 8)
KEY_ACCOUNT = next(p for p in LIST_US["jobPostings"] if p["title"].startswith("Key Account"))


def page(jobs, total):
    return {"total": total, "jobPostings": jobs, "facets": [], "userAuthenticated": False}


def bodies():
    return [json.loads(c.request.body) for c in responses.calls if c.request.method == "POST"]


def detail_calls():
    return [c for c in responses.calls if c.request.method == "GET"]


# Board names


@pytest.mark.parametrize(
    ("board", "parts"),
    [
        ("acme.wd5/Ext", ("acme", "wd5", "Ext")),
        ("acme-co.wd103/External_Careers-1", ("acme-co", "wd103", "External_Careers-1")),
    ],
)
def test_valid_boards(board, parts):
    parsed = parse_board(board)
    assert (parsed.company, parsed.server, parsed.site) == parts
    assert parsed.name == board


@pytest.mark.parametrize(
    "board",
    [
        "acme",
        "acme/Ext",
        "Acme.wd5/Ext",
        "acme.wd/Ext",
        "acme.wd5/",
        "acme.wd5/a b",
        "acme.wd5/a/b",
    ],
)
def test_invalid_boards(board):
    with pytest.raises(SourceError, match="invalid board"):
        parse_board(board)


# Fetching


@responses.activate
def test_wanted_jobs_get_their_details():
    responses.post(URL, json=page([KEY_ACCOUNT], 1))
    responses.get(DETAILS, json=DETAIL_US)
    [posting] = fetch(BOARD, requests.Session(), wanted=lambda t, loc: True, today=TODAY)
    assert posting.uid == "workday:acme.Key-Account-Manager---Austin--TX_JR1937"
    assert posting.company == "acme"
    assert posting.title == "Key Account Manager - Austin, TX"
    assert posting.url == "https://acme.wd5.myworkdayjobs.com/Ext" + KEY_ACCOUNT["externalPath"]
    assert posting.company_url == "https://acme.wd5.myworkdayjobs.com/Ext"
    assert posting.location == "Remote - US"
    assert posting.remote is True
    assert posting.country == "US"
    assert posting.posted == "2026-12-04"
    assert "$83,000.00 - $108,000.00" in posting.description
    assert "<" not in posting.description
    assert posting.pay == ()
    assert detail_calls()[0].request.url.endswith(KEY_ACCOUNT["externalPath"])


@responses.activate
def test_unwanted_jobs_keep_list_data_without_a_detail_request():
    responses.post(URL, json=page(LIST["jobPostings"][:3], 3))
    seen = []
    postings = fetch(BOARD, wanted=lambda t, loc: seen.append((t, loc)) or False, today=TODAY)
    assert len(postings) == 3
    assert detail_calls() == []
    assert seen[0] == (LIST["jobPostings"][0]["title"], "Turkey-Ankara")
    first = postings[0]
    assert (first.description, first.country, first.remote) == ("", "", None)
    assert first.posted == "2026-12-08"
    assert postings[1].location == "France-Paris-Remote"
    assert postings[1].remote is True
    assert postings[1].posted == "2026-12-04"


@responses.activate
def test_a_stored_job_with_a_description_is_reused():
    responses.post(URL, json=page([KEY_ACCOUNT], 1))
    responses.get(DETAILS, json=DETAIL_US)
    [first] = fetch(BOARD, today=TODAY)
    responses.calls.reset()
    [again] = fetch(BOARD, known={first.uid: first}.get, today=TODAY)
    assert again == first
    assert detail_calls() == []


@responses.activate
def test_a_stored_job_without_a_description_gets_its_details():
    responses.post(URL, json=page([KEY_ACCOUNT], 1))
    responses.get(DETAILS, json=DETAIL_US)
    [bare] = fetch(BOARD, wanted=lambda t, loc: False, today=TODAY)
    [full] = fetch(BOARD, known={bare.uid: bare}.get, today=TODAY)
    assert full.description
    assert len(detail_calls()) == 1


@responses.activate
def test_pages_are_read_until_the_first_total():
    jobs = LIST["jobPostings"]
    responses.post(URL, json=page(jobs, 45))
    responses.post(URL, json=page(jobs, 0))
    responses.post(URL, json=page(jobs[:5], 0))
    postings = fetch(BOARD, wanted=lambda t, loc: False, today=TODAY)
    assert [b["offset"] for b in bodies()] == [0, 20, 40]
    assert all(b["limit"] == 20 and b["searchText"] == "" for b in bodies())
    assert len(postings) == 45


@responses.activate
def test_without_a_total_pages_are_read_until_one_is_empty():
    responses.post(URL, json={"jobPostings": LIST["jobPostings"]})
    responses.post(URL, json={"jobPostings": []})
    assert len(fetch(BOARD, wanted=lambda t, loc: False)) == 20
    assert len(bodies()) == 2


@responses.activate
def test_paging_stops_at_the_cap(monkeypatch, caplog):
    monkeypatch.setattr(workday, "MAX_PAGES", 2)
    responses.post(URL, json=page(LIST["jobPostings"], 9999))
    with caplog.at_level(logging.WARNING):
        assert len(fetch(BOARD, wanted=lambda t, loc: False)) == 40
    assert "stopped after 40 jobs" in caplog.text


@responses.activate
@pytest.mark.parametrize("status", [404, 422])
def test_a_missing_board_is_board_not_found(status):
    responses.post(URL, json={"errorCode": "S21"}, status=status)
    with pytest.raises(BoardNotFound, match="check the Workday board"):
        fetch(BOARD)


@responses.activate
@pytest.mark.parametrize("data", [[], {"total": 1}, {"jobPostings": "x"}])
def test_an_unexpected_list_is_an_error(data):
    responses.post(URL, json=data)
    with pytest.raises(SourceError, match="unexpected response shape"):
        fetch(BOARD)


@responses.activate
def test_a_later_page_failing_fails_the_board():
    responses.post(URL, json=page(LIST["jobPostings"], 45))
    responses.post(URL, status=400)
    with pytest.raises(SourceError, match="HTTP 400"):
        fetch(BOARD, wanted=lambda t, loc: False)


@responses.activate
@pytest.mark.parametrize("reply", [{"status": 404}, {"json": {"nothing": 1}}, {"body": "<html>"}])
def test_a_job_whose_details_fail_keeps_list_data(reply, caplog):
    responses.post(URL, json=page([KEY_ACCOUNT], 1))
    responses.get(DETAILS, **reply)
    with caplog.at_level(logging.WARNING):
        [posting] = fetch(BOARD, today=TODAY)
    assert posting.description == ""
    assert posting.location == "Remote - US"
    assert "without details" in caplog.text


@responses.activate
def test_broken_jobs_are_skipped_and_the_rest_kept(caplog):
    good = LIST["jobPostings"][0]
    broken = [
        "not a job",
        {"title": "No path"},
        {"title": "Bad path", "externalPath": "/elsewhere/x"},
        {"title": "", "externalPath": "/job/x/Y_1"},
        {"title": "Query", "externalPath": "/job/x/Y_1?a=b"},
    ]
    responses.post(URL, json=page([*broken, good], 6))
    with caplog.at_level(logging.WARNING):
        postings = fetch(BOARD, wanted=lambda t, loc: False)
    assert [p.title for p in postings] == [good["title"]]
    assert caplog.text.count("skipped posting") == 5


@responses.activate
def test_count_is_one_request():
    responses.post(URL, json=LIST)
    assert workday.count(BOARD) == LIST["total"]
    assert len(responses.calls) == 1


@responses.activate
def test_detail_country_and_extra_places():
    info = DETAIL["jobPostingInfo"] | {"additionalLocations": ["Remote, US", 7]}
    responses.post(URL, json=page([LIST["jobPostings"][0]], 1))
    responses.get(DETAILS, json=DETAIL | {"jobPostingInfo": info})
    [posting] = fetch(BOARD, today=TODAY)
    assert posting.country == "TR"
    assert posting.location == "Turkey-Ankara; Remote, US"
    assert posting.remote is True


# Small parts


@pytest.mark.parametrize(
    ("location", "remote_type", "expected"),
    [
        ("United States Work at Home", None, True),
        ("Work at Home - Wisconsin", None, True),
        ("Work from home - Mexico", None, True),
        ("Remote-USA", None, True),
        ("Bloomfield, CT", "Remote", True),
        ("Bloomfield, CT", None, None),
        ("Homestead, FL", None, None),
    ],
)
def test_remote_from_location_or_remote_type(location, remote_type, expected):
    assert workday._remote(location, remote_type) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Posted Today", "2026-12-08"),
        ("Posted Yesterday", "2026-12-07"),
        ("Posted 1 Day Ago", "2026-12-07"),
        ("Posted 21 Days Ago", "2026-11-17"),
        ("Posted 30+ Days Ago", ""),
        ("posted today", ""),
        (None, ""),
    ],
)
def test_relative_dates(text, expected):
    assert workday._relative_date(text, TODAY) == expected


def test_long_job_paths_keep_their_end():
    path = "/job/US-Remote/" + "Very-Long-Title-" * 20 + "_R0001"
    source_id = workday._source_id("acme", path)
    assert len(source_id) == 128
    assert source_id.startswith("acme.") and source_id.endswith("_R0001")


def test_odd_characters_in_job_ids_are_replaced():
    assert workday._source_id("acme", "/job/x/Lead (AI)_R1") == "acme.Lead--AI-_R1"


@pytest.mark.parametrize(
    ("title", "location", "expected"),
    [
        ("Salesforce Engineer", "Remote - US", True),
        ("Salesforce Engineer", "10 Locations", True),
        ("Salesforce Engineer", "Turkey-Ankara", False),
        ("Account Executive, Salesforce", "Remote - US", False),
        ("Nurse", "Remote - US", False),
    ],
)
def test_wanted_check_uses_titles_and_location(title, location, expected):
    filters = load_config(REPO_CONFIG).filters
    filters = filters.model_copy(
        update={"titles": filters.titles.model_copy(update={"include_any": ["salesforce"]})}
    )
    assert wanted_check(filters)(title, location) is expected


# Inside run


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    config = tmp_path / "local" / "config"
    config.mkdir(parents=True)
    (config / "filters.yml").write_text(
        "salary: {require_listed: false, currency: USD, min_annual: 100000}\n"
        "location: {remote_only: false, countries: []}\n"
        "titles: {include_any: [account], exclude_any: []}\n"
        "description: {exclude_any: []}\n",
        encoding="utf-8",
    )
    (config / "watchlist.yml").write_text(f"workday: [{BOARD}]\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path / "local"


@responses.activate
def test_run_fetches_details_once_then_reuses_them(home, capsys):
    other = LIST["jobPostings"][0]
    responses.post(URL, json=page([KEY_ACCOUNT, other], 2))
    responses.get(DETAILS, json=DETAIL_US)
    assert main(["run", "--today", "2026-12-08"]) == 0
    out = capsys.readouterr().out
    assert "- Boards fetched: 1 ok, 0 failed" in out
    assert "- New matches: 1" in out
    assert len(detail_calls()) == 1
    responses.calls.reset()
    assert main(["run", "--today", "2026-12-09"]) == 0
    assert detail_calls() == []
    decisions = (home / "decisions.csv").read_text(encoding="utf-8")
    assert "workday:acme.Key-Account-Manager---Austin--TX_JR1937" in decisions


# Rate limits


@responses.activate
def test_a_rate_limit_on_details_stops_the_board():
    responses.post(URL, json=page([KEY_ACCOUNT], 1))
    responses.get(DETAILS, status=429)
    with pytest.raises(RateLimited):
        fetch(BOARD, today=TODAY)


@responses.activate
def test_workday_waits_longer_and_paces_its_requests(waits):
    responses.post(URL, status=429)
    with pytest.raises(RateLimited):
        fetch(BOARD)
    assert [w for w in waits if w >= 30] == list(workday.RETRY_WAITS)
    assert len(responses.calls) == 1 + len(workday.RETRY_WAITS)
    assert workday.PACER.seconds >= 1


CHALLENGE = json.loads((FIXTURES / "challenge.json").read_text(encoding="utf-8"))


@responses.activate
def test_workday_sends_its_configured_user_agent(monkeypatch):
    monkeypatch.setattr(workday, "USER_AGENT", "Mozilla/5.0 Test")
    responses.post(URL, json=page([KEY_ACCOUNT], 1))
    responses.get(DETAILS, json=DETAIL_US)
    fetch(BOARD, today=TODAY)
    assert {c.request.headers["User-Agent"] for c in responses.calls} == {"Mozilla/5.0 Test"}


@responses.activate
def test_workday_says_jobscouter_by_default():
    responses.post(URL, json=page([], 0))
    fetch(BOARD, today=TODAY)
    assert responses.calls[0].request.headers["User-Agent"] == "jobscouter"


@responses.activate
def test_run_stops_all_workday_boards_at_the_first_bot_check(home, capsys, waits):
    (home / "config" / "watchlist.yml").write_text(
        "workday: [acme.wd5/Ext, beta.wd1/Jobs, gamma.wd3/Careers]\ngreenhouse: [board-a]\n",
        encoding="utf-8",
    )
    responses.post(URL, status=CHALLENGE["status"], headers=CHALLENGE["headers"], body="<html>")
    responses.get("https://boards-api.greenhouse.io/v1/boards/board-a/jobs", json={"jobs": []})
    assert main(["run", "--today", "2026-12-08"]) == 0
    out = capsys.readouterr().out
    assert len([c for c in responses.calls if "myworkdayjobs" in c.request.url]) == 1
    assert not [w for w in waits if w >= min(workday.RETRY_WAITS)]
    assert "blocked by a bot check" in out
    assert "- workday: 2 boards skipped after a bot check (ADR 0021)" in out


@responses.activate
def test_run_uses_the_user_agent_from_the_watchlist(home):
    (home / "config" / "watchlist.yml").write_text(
        "workday: [acme.wd5/Ext]\nworkday_user_agent: 'Mozilla/5.0 Test'\n", encoding="utf-8"
    )
    responses.post(URL, json=page([], 0))
    main(["run", "--today", "2026-12-08"])
    assert responses.calls[0].request.headers["User-Agent"] == "Mozilla/5.0 Test"


@responses.activate
def test_run_skips_the_other_workday_boards_after_a_rate_limit(home, capsys):
    (home / "config" / "watchlist.yml").write_text(
        "workday: [acme.wd5/Ext, beta.wd1/Jobs, gamma.wd3/Careers]\ngreenhouse: [board-a]\n",
        encoding="utf-8",
    )
    responses.post(URL, status=429)
    gh = json.loads(
        (FIXTURES.parent / "greenhouse" / "jobs_sample.json").read_text(encoding="utf-8")
    )
    responses.get("https://boards-api.greenhouse.io/v1/boards/board-a/jobs", json=gh)
    assert main(["run", "--today", "2026-12-08"]) == 0
    out = capsys.readouterr().out
    assert "- Boards fetched: 1 ok, 1 failed" in out
    assert "rate limited (HTTP 429)" in out
    assert "- workday: 2 boards skipped after a rate limit; try again later" in out
    assert not any("beta" in c.request.url or "gamma" in c.request.url for c in responses.calls)
