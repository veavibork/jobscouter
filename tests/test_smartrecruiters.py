import json
import logging
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
import responses

from jobscouter.cli import main
from jobscouter.sources import SourceError, smartrecruiters
from jobscouter.sources.smartrecruiters import LIST_URL, fetch

FIXTURES = Path(__file__).parent / "fixtures" / "smartrecruiters"
LIST = json.loads((FIXTURES / "postings_list.json").read_text(encoding="utf-8"))
DETAIL = json.loads((FIXTURES / "posting_detail.json").read_text(encoding="utf-8"))
BOARD = "acme"
URL = LIST_URL.format(board=BOARD)
DETAILS = re.compile(re.escape(URL + "/") + r"\d+")
ARCHITECT = next(p for p in LIST["content"] if p["id"] == DETAIL["id"])
BERLIN = LIST["content"][0]


def page(jobs, total):
    return {"offset": 0, "limit": 100, "totalFound": total, "content": jobs}


def list_calls():
    return [c for c in responses.calls if urlsplit(c.request.url).path.endswith("/postings")]


def detail_calls():
    return [c for c in responses.calls if DETAILS.match(c.request.url.split("?")[0])]


def offsets():
    return [parse_qs(urlsplit(c.request.url).query)["offset"][0] for c in list_calls()]


# Fetching


@responses.activate
def test_wanted_jobs_get_their_details():
    responses.get(URL, json=page([ARCHITECT], 1))
    responses.get(DETAILS, json=DETAIL)
    [posting] = fetch(BOARD, requests.Session(), wanted=lambda t, loc: True)
    assert posting.uid == "smartrecruiters:744000164321029"
    assert posting.company == "acme"
    assert posting.title == "Senior Solutions Architect — Enterprise AI Infrastructure"
    assert posting.url == DETAIL["postingUrl"]
    assert posting.company_url == "https://careers.smartrecruiters.com/acme"
    assert posting.location == "Raleigh, NC, United States"
    assert posting.remote is True
    assert posting.country == "US"
    assert posting.posted == "2026-11-30"
    assert posting.description.startswith("Job Description\n")
    assert "\n\nQualifications\n" in posting.description
    assert "<" not in posting.description
    assert detail_calls()[0].request.url.split("?")[0] == f"{URL}/744000164321029"


@responses.activate
def test_unwanted_jobs_keep_list_data_without_a_detail_request():
    responses.get(URL, json=page([BERLIN, ARCHITECT], 2))
    seen = []
    postings = fetch(BOARD, wanted=lambda t, loc: seen.append((t, loc)) or False)
    assert detail_calls() == []
    assert seen[0] == (BERLIN["name"], "Berlin, BE, Germany")
    first = postings[0]
    assert (first.description, first.country, first.remote) == ("", "DE", True)
    assert first.url == f"https://jobs.smartrecruiters.com/acme/{BERLIN['id']}"
    assert first.posted == "2026-12-07"


@responses.activate
def test_a_stored_job_with_a_description_is_reused():
    responses.get(URL, json=page([ARCHITECT], 1))
    responses.get(DETAILS, json=DETAIL)
    [first] = fetch(BOARD)
    responses.calls.reset()
    [again] = fetch(BOARD, known={first.uid: first}.get)
    assert again == first
    assert detail_calls() == []


@responses.activate
def test_a_stored_job_without_a_description_gets_its_details():
    responses.get(URL, json=page([ARCHITECT], 1))
    responses.get(DETAILS, json=DETAIL)
    [bare] = fetch(BOARD, wanted=lambda t, loc: False)
    [full] = fetch(BOARD, known={bare.uid: bare}.get)
    assert full.description
    assert len(detail_calls()) == 1


@responses.activate
def test_pages_are_read_until_the_total():
    jobs = LIST["content"]
    responses.get(URL, json=page(jobs, 90))
    responses.get(URL, json=page(jobs[:8], 90))
    responses.get(URL, json=page(jobs[:1], 90))
    postings = fetch(BOARD, wanted=lambda t, loc: False)
    assert offsets() == ["0", "100"]
    assert len(postings) == 90


@responses.activate
def test_an_empty_page_ends_paging():
    responses.get(URL, json=page(LIST["content"], 500))
    responses.get(URL, json=page([], 500))
    assert len(fetch(BOARD, wanted=lambda t, loc: False)) == len(LIST["content"])
    assert offsets() == ["0", "100"]


@responses.activate
def test_paging_stops_at_the_cap(monkeypatch, caplog):
    monkeypatch.setattr(smartrecruiters, "MAX_PAGES", 2)
    responses.get(URL, json=page(LIST["content"], 99999))
    with caplog.at_level(logging.WARNING):
        assert len(fetch(BOARD, wanted=lambda t, loc: False)) == 2 * len(LIST["content"])
    assert "stopped after" in caplog.text


@responses.activate
def test_an_unknown_company_is_an_empty_board():
    responses.get(URL, json=page([], 0))
    assert fetch(BOARD) == []


@responses.activate
@pytest.mark.parametrize(
    "data", [[], {"content": []}, {"totalFound": 1}, {"totalFound": True, "content": []}]
)
def test_an_unexpected_list_is_an_error(data):
    responses.get(URL, json=data)
    with pytest.raises(SourceError, match="unexpected response shape"):
        fetch(BOARD)


@pytest.mark.parametrize("board", ["", "a/b", "../x", "a b"])
def test_invalid_boards(board):
    with pytest.raises(SourceError, match="invalid board"):
        fetch(board)


@responses.activate
@pytest.mark.parametrize("reply", [{"status": 404}, {"json": {"nothing": 1}}, {"body": "<html>"}])
def test_a_job_whose_details_fail_keeps_list_data(reply, caplog):
    responses.get(URL, json=page([ARCHITECT], 1))
    responses.get(DETAILS, **reply)
    with caplog.at_level(logging.WARNING):
        [posting] = fetch(BOARD)
    assert posting.description == ""
    assert posting.location == "Raleigh, NC, United States"
    assert "without details" in caplog.text


@responses.activate
def test_a_posting_url_off_the_public_site_is_not_used():
    responses.get(URL, json=page([ARCHITECT], 1))
    responses.get(DETAILS, json=DETAIL | {"postingUrl": "https://evil.example/x"})
    [posting] = fetch(BOARD)
    assert posting.url == "https://jobs.smartrecruiters.com/acme/744000164321029"
    assert posting.description


@responses.activate
def test_broken_jobs_are_skipped_and_the_rest_kept(caplog):
    broken = [
        "not a job",
        {"name": "No id"},
        {"id": "12a", "name": "Bad id"},
        {"id": "12", "name": ""},
    ]
    responses.get(URL, json=page([*broken, BERLIN], 5))
    with caplog.at_level(logging.WARNING):
        postings = fetch(BOARD, wanted=lambda t, loc: False)
    assert [p.title for p in postings] == [BERLIN["name"]]
    assert caplog.text.count("skipped posting") == 4


@responses.activate
def test_count_is_one_small_request():
    responses.get(URL, json=page(LIST["content"][:1], 82))
    assert smartrecruiters.count(BOARD) == 82
    [call] = responses.calls
    assert parse_qs(urlsplit(call.request.url).query)["limit"] == ["1"]


# Small parts


@pytest.mark.parametrize(
    ("place", "location", "remote", "country"),
    [
        ({"fullLocation": "Austin, TX, US", "remote": False}, "Austin, TX, US", False, ""),
        ({"city": "Austin", "region": "TX", "country": "us"}, "Austin, TX, us", None, "US"),
        ({"country": "usa", "remote": "yes"}, "usa", None, ""),
        (None, "", None, ""),
    ],
)
def test_location_parts(place, location, remote, country):
    assert smartrecruiters._location(place) == location
    assert smartrecruiters._remote(place) is remote
    assert smartrecruiters._country(place) == country


# Inside run


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    config = tmp_path / "local" / "config"
    config.mkdir(parents=True)
    (config / "filters.yml").write_text(
        "salary: {require_listed: false, currency: USD, min_annual: 100000}\n"
        "location: {remote_only: true, countries: [US]}\n"
        "titles: {include_any: [architect], exclude_any: []}\n"
        "description: {exclude_any: []}\n",
        encoding="utf-8",
    )
    (config / "watchlist.yml").write_text(
        f"smartrecruiters: [{BOARD}]\nuse_smartrecruiters: true\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path / "local"


@responses.activate
def test_run_fetches_details_once_then_reuses_them(home, capsys):
    responses.get(URL, json=page([ARCHITECT, BERLIN], 2))
    responses.get(DETAILS, json=DETAIL)
    assert main(["run", "--today", "2026-12-08"]) == 0
    out = capsys.readouterr().out
    assert "- Boards fetched: 1 ok, 0 failed" in out
    assert "- New matches: 1" in out
    assert len(detail_calls()) == 1
    responses.calls.reset()
    assert main(["run", "--today", "2026-12-09"]) == 0
    assert detail_calls() == []
    decisions = (home / "decisions.csv").read_text(encoding="utf-8")
    assert "smartrecruiters:744000164321029" in decisions
