import copy
import json
import logging
from pathlib import Path

import pytest
import requests
import responses
from responses import matchers

from jobscouter.posting import PayInterval
from jobscouter.sources import SourceError
from jobscouter.sources._html import tidy_text
from jobscouter.sources.ashby import API_URL, fetch, parse, parse_interval

FIXTURE = Path(__file__).parent / "fixtures" / "ashby" / "job_board_sample.json"
YEAR, HOUR = PayInterval.YEAR, PayInterval.HOUR


@pytest.fixture
def sample() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def by_id(sample) -> dict:
    return {p.source_id[:8]: p for p in parse(sample, "example")}


def one_job(sample, **changes) -> dict:
    job = copy.deepcopy(sample["jobs"][0])
    job.update(changes)
    return job


def parse_one(job) -> object:
    return parse({"jobs": [job]}, "example")[0]


def test_parses_every_posting_in_fixture(sample):
    assert len(parse(sample, "example")) == 12


def test_maps_core_fields(by_id):
    p = by_id["c414f15f"]
    assert p.uid == "ashby:c414f15f-60c4-40b5-a896-d2ad6c7f4415"
    assert p.source == "ashby"
    assert p.company == "example"
    assert p.title == "Senior Technical Program Manager - Security"
    assert p.url == "https://jobs.ashbyhq.com/openai/c414f15f-60c4-40b5-a896-d2ad6c7f4415"
    assert p.company_url == "https://jobs.ashbyhq.com/example"
    assert p.posted == "2026-06-25"
    assert p.country == "US"


def test_location_joins_primary_and_secondary(by_id):
    assert by_id["c414f15f"].location == (
        "US - Remote; New York City; Seattle; Washington, DC; San Francisco"
    )


def test_every_salary_tier_is_kept_with_its_title(by_id):
    pays = [(p.min, p.max, p.currency, p.interval, p.label) for p in by_id["c414f15f"].pay]
    assert pays == [
        (207000, 285000, "USD", YEAR, "San Francisco, Seattle or New York"),
        (186300, 256500, "USD", YEAR, "Zone A"),
        (165400, 228000, "USD", YEAR, "Zone B"),
    ]
    assert all(not p.interval_guessed for p in by_id["c414f15f"].pay)


def test_equity_and_commission_components_are_not_pay(by_id):
    assert [(p.min, p.max) for p in by_id["98a36c10"].pay] == [(174000, 276000), (156600, 220500)]
    assert [(p.min, p.max) for p in by_id["9e7a062f"].pay] == [(250000, 300000)]


def test_hourly_tier_without_title(by_id):
    (pay,) = by_id["cc3fcfe8"].pay
    assert (pay.min, pay.max, pay.interval, pay.label) == (90, 90, HOUR, "")


def test_other_currencies_are_kept(by_id):
    (pay,) = by_id["aac04978"].pay
    assert (pay.currency, by_id["aac04978"].country) == ("EUR", "DE")


def test_no_salary_tiers_gives_empty_pay(by_id):
    assert by_id["54fc9546"].pay == ()


@pytest.mark.parametrize(
    ("job_id", "country"),
    [("b1b99030", "US"), ("690d374c", "US"), ("404383af", "DE"), ("bdb70fa3", "")],
)
def test_country_names_become_codes(by_id, job_id, country):
    assert by_id[job_id].country == country


@pytest.mark.parametrize(
    ("job_id", "expected"),
    [
        ("c414f15f", True),
        ("aac04978", False),
        ("9e7a062f", False),
        ("98a36c10", None),
        ("bdb70fa3", True),
    ],
)
def test_remote(by_id, job_id, expected):
    assert by_id[job_id].remote is expected


@pytest.mark.parametrize(
    ("workplace", "is_remote", "location", "expected"),
    [
        ("Remote", False, "Austin", True),
        ("Hybrid", True, "Austin", False),
        (None, True, "Austin", True),
        (None, False, "Austin", False),
        (None, None, "Remote - US", True),
        (None, None, "Austin", None),
    ],
)
def test_remote_priority(sample, workplace, is_remote, location, expected):
    job = one_job(
        sample, workplaceType=workplace, isRemote=is_remote, location=location,
        secondaryLocations=[],
    )  # fmt: skip
    assert parse_one(job).remote is expected


def test_description_is_plain_text(by_id, sample):
    for p in by_id.values():
        assert "<" not in p.description
    raw = sample["jobs"][0]["descriptionPlain"]
    assert by_id["c414f15f"].description == tidy_text(raw)


def test_plain_description_is_tidied(sample):
    job = one_job(sample, descriptionPlain="About us\n \n\n\n\nWe build.\n\n\n")
    assert parse_one(job).description == "About us\n\nWe build."


def test_falls_back_to_html_description(sample):
    job = one_job(sample, descriptionPlain=None, descriptionHtml="<p>Build <b>things</b></p>")
    assert parse_one(job).description == "Build things"


def test_unlisted_postings_are_skipped(sample):
    sample["jobs"][0]["isListed"] = False
    assert len(parse(sample, "example")) == 11


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1 YEAR", PayInterval.YEAR),
        ("1 MONTH", PayInterval.MONTH),
        ("1 WEEK", PayInterval.WEEK),
        ("1 DAY", PayInterval.DAY),
        ("1 HOUR", PayInterval.HOUR),
        ("NONE", None),
        ("2 YEAR", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_interval(value, expected):
    assert parse_interval(value) is expected


def salary_tier(**component) -> dict:
    base = {
        "compensationType": "Salary",
        "interval": "1 YEAR",
        "currencyCode": "USD",
        "minValue": 100000,
        "maxValue": 120000,
    }
    return {"title": "Tier", "components": [{**base, **component}]}


@pytest.mark.parametrize(
    "component",
    [
        {"minValue": 200000, "maxValue": 100000},
        {"currencyCode": "dollars"},
        {"currencyCode": None},
        {"minValue": "100000"},
        {"minValue": True},
        {"minValue": float("nan")},
        {"minValue": None, "maxValue": None},
        {"interval": "NONE"},
        {"interval": "per year"},
    ],
)
def test_bad_salary_component_is_skipped_but_posting_kept(sample, component, caplog):
    job = one_job(sample)
    job["compensation"] = {"compensationTiers": [salary_tier(**component), salary_tier()]}
    with caplog.at_level(logging.WARNING):
        posting = parse_one(job)
    assert [(p.min, p.max) for p in posting.pay] == [(100000, 120000)]
    assert "skipped pay range" in caplog.text


def test_duplicate_tiers_are_merged(sample):
    job = one_job(sample)
    job["compensation"] = {"compensationTiers": [salary_tier(), salary_tier()]}
    assert len(parse_one(job).pay) == 1


@pytest.mark.parametrize("compensation", [None, {}, {"compensationTiers": None}, "text"])
def test_missing_compensation_is_tolerated(sample, compensation):
    assert parse_one(one_job(sample, compensation=compensation)).pay == ()


def test_long_tier_title_is_capped(sample):
    job = one_job(sample)
    tier = salary_tier()
    tier["title"] = "Z" * 500
    job["compensation"] = {"compensationTiers": [tier]}
    assert len(parse_one(job).pay[0].label) <= 100


@pytest.mark.parametrize("country", ["Atlantis", 7, None, ""])
def test_unknown_country_is_blank(sample, country):
    job = one_job(sample, address={"postalAddress": {"addressCountry": country}})
    assert parse_one(job).country == ""


def test_bad_job_is_skipped_and_logged(sample, caplog):
    sample["jobs"][0]["jobUrl"] = "http://insecure.example/job"
    del sample["jobs"][1]["title"]
    sample["jobs"][2]["id"] = None
    sample["jobs"][3] = "not a dict"
    with caplog.at_level(logging.WARNING):
        postings = parse(sample, "example")
    assert len(postings) == 8
    assert caplog.text.count("skipped posting") == 4


@pytest.mark.parametrize("data", [[], "text", {"no_jobs": []}, {"jobs": "nope"}, None])
def test_wrong_top_level_shape_raises(data):
    with pytest.raises(SourceError, match="unexpected response shape"):
        parse(data, "example")


@responses.activate
def test_fetch_calls_the_documented_endpoint(sample):
    responses.get(
        API_URL.format(board="example-co"),
        json=sample,
        match=[matchers.query_param_matcher({"includeCompensation": "true"})],
    )
    assert len(fetch("example-co")) == 12


@responses.activate
def test_fetch_unknown_board_raises_clear_error():
    responses.get(API_URL.format(board="nope"), body="Not Found", status=404)
    with pytest.raises(SourceError, match="ashby board 'nope' not found"):
        fetch("nope")


@responses.activate
def test_fetch_server_error_raises():
    responses.get(API_URL.format(board="example-co"), status=503)
    with pytest.raises(SourceError, match="HTTP 503"):
        fetch("example-co")


@responses.activate
def test_fetch_network_error_raises():
    responses.get(API_URL.format(board="example-co"), body=requests.ConnectionError("down"))
    with pytest.raises(SourceError, match="request failed"):
        fetch("example-co")


@pytest.mark.parametrize("token", ["../etc", "a/b", "a?b=c", "", "has space"])
def test_unsafe_token_rejected_before_any_request(token):
    with responses.RequestsMock() as rsps:
        with pytest.raises(SourceError, match="invalid board token"):
            fetch(token)
        assert len(rsps.calls) == 0
