import json
import logging
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
import responses

from jobscouter.cli import main
from jobscouter.posting import PayInterval
from jobscouter.sources import BoardNotFound, SourceError, rippling
from jobscouter.sources.rippling import LIST_URL, fetch

FIXTURES = Path(__file__).parent / "fixtures" / "rippling"
LIST = json.loads((FIXTURES / "jobs_list.json").read_text(encoding="utf-8"))
DETAIL = json.loads((FIXTURES / "job_detail.json").read_text(encoding="utf-8"))
BOARD = "acme"
URL = LIST_URL.format(board=BOARD)
DETAILS = re.compile(
    re.escape("https://api.rippling.com/platform/api/ats/v1/board/acme/jobs/") + "[0-9a-f-]{36}"
)
JOB = next(j for j in LIST["items"] if j["id"] == DETAIL["uuid"])
JOB_ID = DETAIL["uuid"]
UNIQUE = len({j["id"] for j in LIST["items"]})


def page(jobs, total_pages=1):
    return {
        "items": jobs,
        "page": 0,
        "pageSize": 100,
        "totalItems": len(jobs),
        "totalPages": total_pages,
    }  # noqa: E501


def list_calls():
    return [c for c in responses.calls if c.request.url.startswith(URL)]


def detail_calls():
    return [c for c in responses.calls if DETAILS.match(c.request.url)]


def pages_asked():
    return [parse_qs(urlsplit(c.request.url).query)["page"][0] for c in list_calls()]


def job(workplace="REMOTE", country="US", **extra):
    place = {"name": "Somewhere", "countryCode": country, "workplaceType": workplace}
    return {"id": JOB_ID, "name": "Data Engineer", "locations": [place]} | extra


# Fetching


@responses.activate
def test_wanted_jobs_get_their_details():
    responses.get(URL, json=page([JOB]))
    responses.get(DETAILS, json=DETAIL)
    [posting] = fetch(BOARD, requests.Session(), wanted=lambda t, loc: True)
    assert posting.uid == f"rippling:{JOB_ID}"
    assert posting.company == "acme"
    assert posting.title == "Event Registration Manager"
    assert posting.url == f"https://ats.rippling.com/acme/jobs/{JOB_ID}"
    assert posting.company_url == "https://ats.rippling.com/acme/jobs"
    assert posting.location == "Remote (Sacramento, California, US)"
    assert posting.remote is True
    assert posting.country == "US"
    assert posting.posted == "2026-11-05"
    assert posting.description
    assert "<" not in posting.description
    [pay] = posting.pay
    assert (pay.min, pay.max, pay.currency, pay.interval) == (24.04, 26.44, "USD", PayInterval.HOUR)
    assert pay.label == "Remote (Sacramento, CA, US)"


@responses.activate
def test_unwanted_jobs_keep_list_data_without_a_detail_request():
    responses.get(URL, json=page(LIST["items"]))
    seen = []
    postings = fetch(BOARD, wanted=lambda t, loc: seen.append((t, loc)) or False)
    assert len(postings) == UNIQUE
    assert detail_calls() == []
    assert seen[0] == (LIST["items"][0]["name"], LIST["items"][0]["locations"][0]["name"])
    first = postings[0]
    assert (first.description, first.pay, first.posted) == ("", (), "")
    assert (first.remote, first.country) == (True, "US")


@responses.activate
def test_a_stored_job_with_a_description_is_reused():
    responses.get(URL, json=page([JOB]))
    responses.get(DETAILS, json=DETAIL)
    [first] = fetch(BOARD)
    responses.calls.reset()
    [again] = fetch(BOARD, known={first.uid: first}.get)
    assert again == first
    assert detail_calls() == []


@responses.activate
def test_a_stored_job_without_a_description_gets_its_details():
    responses.get(URL, json=page([JOB]))
    responses.get(DETAILS, json=DETAIL)
    [bare] = fetch(BOARD, wanted=lambda t, loc: False)
    [full] = fetch(BOARD, known={bare.uid: bare}.get)
    assert full.description
    assert len(detail_calls()) == 1


@responses.activate
def test_pages_are_read_until_the_last():
    jobs = LIST["items"]
    responses.get(URL, json=page(jobs, 3))
    responses.get(URL, json=page(jobs, 3))
    responses.get(URL, json=page(jobs[:1], 3))
    postings = fetch(BOARD, wanted=lambda t, loc: False)
    assert pages_asked() == ["0", "1", "2"]
    assert len(postings) == UNIQUE


@responses.activate
def test_without_a_page_count_pages_are_read_until_one_is_empty():
    responses.get(URL, json={"items": LIST["items"]})
    responses.get(URL, json={"items": []})
    assert len(fetch(BOARD, wanted=lambda t, loc: False)) == UNIQUE
    assert pages_asked() == ["0", "1"]


@responses.activate
def test_paging_stops_at_the_cap(monkeypatch, caplog):
    monkeypatch.setattr(rippling, "MAX_PAGES", 2)
    responses.get(URL, json=page(LIST["items"], 999))
    with caplog.at_level(logging.WARNING):
        assert len(fetch(BOARD, wanted=lambda t, loc: False)) == UNIQUE
    assert pages_asked() == ["0", "1"]
    assert "stopped after" in caplog.text


@responses.activate
def test_a_missing_board_is_board_not_found():
    responses.get(URL, json={"error_code": "RESOURCE_NOT_FOUND"}, status=404)
    with pytest.raises(BoardNotFound, match="check the Rippling board"):
        fetch(BOARD)


@responses.activate
@pytest.mark.parametrize("data", [[], {"items": "x"}, {"totalPages": 1}])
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
    responses.get(URL, json=page([JOB]))
    responses.get(DETAILS, **reply)
    with caplog.at_level(logging.WARNING):
        [posting] = fetch(BOARD)
    assert posting.description == ""
    assert posting.location == "Remote (Sacramento, California, US)"
    assert "without details" in caplog.text


@responses.activate
def test_broken_jobs_are_skipped_and_the_rest_kept(caplog):
    broken = [
        "not a job",
        {"name": "No id"},
        {"id": "12", "name": "Bad id"},
        {"id": "00000000-1111-4222-8333-444444444444", "name": ""},
    ]
    responses.get(URL, json=page([*broken, JOB]))
    with caplog.at_level(logging.WARNING):
        postings = fetch(BOARD, wanted=lambda t, loc: False)
    assert [p.title for p in postings] == [JOB["name"]]
    assert caplog.text.count("skipped posting") == 4


@responses.activate
def test_bad_pay_ranges_are_skipped(caplog):
    good = DETAIL["payRangeDetails"][0]
    ranges = [good, good, {"frequency": "FORTNIGHT", "currency": "USD", "rangeStart": 1}, "x",
              {"frequency": "YEAR", "currency": "", "rangeStart": 1}]  # fmt: skip
    responses.get(URL, json=page([JOB]))
    responses.get(DETAILS, json=DETAIL | {"payRangeDetails": ranges})
    with caplog.at_level(logging.WARNING):
        [posting] = fetch(BOARD)
    assert len(posting.pay) == 1
    assert caplog.text.count("skipped pay range") == 3


@responses.activate
def test_count_is_one_small_request():
    responses.get(URL, json={"items": LIST["items"][:1], "totalItems": 11, "totalPages": 11})
    assert rippling.count(BOARD) == 11
    [call] = responses.calls
    assert parse_qs(urlsplit(call.request.url).query)["pageSize"] == ["1"]


# Small parts


@pytest.mark.parametrize(
    ("kinds", "expected"),
    [
        (["REMOTE"], True),
        (["ON_SITE"], False),
        (["HYBRID", "ON_SITE"], False),
        (["HYBRID", "REMOTE"], True),
        (["SPACE"], None),
        ([], None),
    ],
)
def test_remote_comes_from_the_workplace_type(kinds, expected):
    assert rippling._remote([{"workplaceType": k} for k in kinds]) is expected


@pytest.mark.parametrize(
    ("codes", "expected"),
    [(["US"], "US"), (["US", "US"], "US"), (["US", "CA"], ""), (["usa"], ""), ([None], "")],
)
def test_country_is_set_only_when_all_places_agree(codes, expected):
    assert rippling._country([{"countryCode": c} for c in codes]) == expected


@responses.activate
def test_a_job_listed_once_per_place_is_one_posting():
    responses.get(URL, json=page(LIST["items"]))
    postings = fetch(BOARD, wanted=lambda t, loc: False)
    assert len(postings) == len({j["id"] for j in LIST["items"]}) == 7
    [events] = [p for p in postings if p.title == "Events Manager - Logistics"]
    assert events.location == "OR; WA; NV; Remote (California, US); AZ"
    assert (events.remote, events.country) == (True, "US")


@responses.activate
def test_several_places_are_joined():
    places = [{"name": "Austin, TX"}, {"name": "Remote (US)"}, "x"]
    responses.get(URL, json=page([job(locations=places)]))
    [posting] = fetch(BOARD, wanted=lambda t, loc: False)
    assert posting.location == "Austin, TX; Remote (US)"


# Inside run


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    config = tmp_path / "local" / "config"
    config.mkdir(parents=True)
    (config / "filters.yml").write_text(
        "salary: {require_listed: false, currency: USD, min_annual: 10000}\n"
        "location: {remote_only: true, countries: [US]}\n"
        "titles: {include_any: [registration], exclude_any: []}\n"
        "description: {exclude_any: []}\n",
        encoding="utf-8",
    )
    (config / "watchlist.yml").write_text(f"rippling: [{BOARD}]\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path / "local"


@responses.activate
def test_run_fetches_details_once_then_reuses_them(home, capsys):
    responses.get(URL, json=page(LIST["items"]))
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
    assert f"rippling:{JOB_ID}" in decisions
