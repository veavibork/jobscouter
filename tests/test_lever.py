import copy
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest
import requests
import responses
from responses import matchers

from jobscouter.posting import PayInterval
from jobscouter.sources import SourceError
from jobscouter.sources._html import tidy_text
from jobscouter.sources.lever import API_URL, THOUSANDS_LABEL, fetch, parse, parse_interval

FIXTURE = Path(__file__).parent / "fixtures" / "lever" / "postings_sample.json"
YEAR, HOUR = PayInterval.YEAR, PayInterval.HOUR


@pytest.fixture
def sample() -> list:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def by_id(sample) -> dict:
    return {p.source_id[:8]: p for p in parse(sample, "example")}


def one_job(sample, **changes) -> dict:
    job = copy.deepcopy(sample[0])
    job.update(changes)
    return job


def pay_of(sample, salary_range) -> tuple:
    return parse([one_job(sample, salaryRange=salary_range)], "example")[0].pay


def test_parses_every_posting_in_fixture(sample):
    assert len(parse(sample, "example")) == 13


def test_maps_core_fields(by_id):
    p = by_id["3de75f8b"]
    assert p.uid == "lever:3de75f8b-9ddc-4908-b67d-d6e91bafd9e2"
    assert p.source == "lever"
    assert p.company == "example"
    assert p.title == "AI Engineer"
    assert p.url == "https://jobs.lever.co/brillio-2/3de75f8b-9ddc-4908-b67d-d6e91bafd9e2"
    assert p.location == "Dallas, Texas, United States"
    assert p.country == "US"
    assert p.company_url == "https://jobs.lever.co/example"


def test_annual_range(by_id):
    (pay,) = by_id["3de75f8b"].pay
    assert (pay.min, pay.max, pay.currency, pay.interval) == (75000, 90000, "USD", YEAR)
    assert pay.label == ""
    assert pay.interval_guessed is False


def test_hourly_range(by_id):
    (pay,) = by_id["ad47c4e9"].pay
    assert (pay.min, pay.max, pay.interval) == (30, 40, HOUR)


def test_small_annual_amount_is_read_as_thousands(by_id):
    (pay,) = by_id["642b78bd"].pay
    assert (pay.min, pay.max, pay.interval) == (140000, 150000, YEAR)
    assert pay.label == THOUSANDS_LABEL


def test_placeholder_amount_is_treated_as_not_listed(by_id):
    assert by_id["3d2f9dd9"].pay == ()


def test_other_currencies_are_kept(by_id):
    assert by_id["95383357"].pay[0].currency == "EUR"
    assert by_id["fefd423f"].pay[0].currency == "GBP"


def test_no_structured_pay_gives_empty_tuple(by_id):
    assert by_id["cf13d272"].pay == ()


def test_all_locations_are_joined(by_id):
    assert by_id["2a7e5cff"].location == "Chicago,IL; New York; San Francisco"


def test_country_code_is_kept(by_id):
    assert by_id["fefd423f"].country == "GB"
    assert by_id["0ccbe620"].country == "US"


@pytest.mark.parametrize(
    ("job_id", "expected"),
    [
        ("3de75f8b", False),
        ("ad47c4e9", True),
        ("642b78bd", False),
        ("cf13d272", True),
        ("0ccbe620", True),
        ("58ab7ab8", None),
        ("9ac55b31", False),
    ],
)
def test_remote_from_workplace_type(by_id, job_id, expected):
    assert by_id[job_id].remote is expected


@pytest.mark.parametrize(
    ("workplace", "location", "expected"),
    [
        ("on-site", "Austin, TX", False),
        ("unspecified", "Remote - US", True),
        (None, "Austin, TX", None),
    ],
)
def test_remote_fallbacks(sample, workplace, location, expected):
    job = one_job(sample, workplaceType=workplace)
    job["categories"] = {"location": location, "allLocations": [location]}
    assert parse([job], "example")[0].remote is expected


def test_description_is_plain_text_with_every_section(sample, by_id):
    for p in by_id.values():
        assert "<" not in p.description
        assert "&amp;" not in p.description
    raw = next(j for j in sample if j["id"].startswith("95383357"))
    text = by_id["95383357"].description
    assert tidy_text(raw["descriptionPlain"])[:40] in text
    assert raw["lists"][0]["text"] in text
    assert tidy_text(raw["additionalPlain"])[:30] in text


def test_description_sections_are_tidied(sample):
    job = one_job(
        sample,
        descriptionPlain="About us\n \n\n\nWe build.\n\n",
        lists=[{"text": "You will", "content": "<li>Plan</li><li>Build</li>"}],
        additionalPlain="\n\nApply   now.\n",
        salaryDescriptionPlain="",
    )
    expected = "About us\n\nWe build.\n\nYou will\n\n- Plan\n- Build\n\nApply now."
    assert parse([job], "example")[0].description == expected


def test_posting_without_description_is_kept(by_id):
    assert by_id["3de75f8b"].description == ""


def test_salary_description_is_part_of_description(sample):
    job = one_job(sample, salaryDescriptionPlain="Base pay is $120,000 to $150,000.")
    assert "$120,000 to $150,000" in parse([job], "example")[0].description


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("per-year-salary", PayInterval.YEAR),
        ("per-month-salary", PayInterval.MONTH),
        ("per-week-salary", PayInterval.WEEK),
        ("per-day-wage", PayInterval.DAY),
        ("per-hour-wage", PayInterval.HOUR),
        ("one-time", None),
        ("", None),
        (None, None),
        (5, None),
    ],
)
def test_parse_interval(value, expected):
    assert parse_interval(value) is expected


@pytest.mark.parametrize(
    ("salary_range", "expected"),
    [
        ({"min": 140, "max": 150, "interval": "per-year-salary"}, (140000, 150000, True)),
        ({"min": 120, "max": 999, "interval": "per-year-salary"}, (120000, 999000, True)),
        ({"min": 1000, "max": 2000, "interval": "per-year-salary"}, (1000, 2000, False)),
        ({"min": 140, "interval": "per-year-salary"}, (140000, None, True)),
        ({"min": 30, "max": 40, "interval": "per-hour-wage"}, (30, 40, False)),
        ({"min": 5, "max": 8, "interval": "per-month-salary"}, (5, 8, False)),
    ],
)
def test_thousands_rule_applies_to_annual_only(sample, salary_range, expected):
    (pay,) = pay_of(sample, {"currency": "USD", **salary_range})
    assert (pay.min, pay.max, pay.label == THOUSANDS_LABEL) == expected


@pytest.mark.parametrize(
    "salary_range",
    [
        {"min": 1, "max": 1, "currency": "USD", "interval": "per-year-salary"},
        {"min": 0, "max": 9.99, "currency": "USD", "interval": "per-year-salary"},
    ],
)
def test_placeholder_annual_amounts_are_dropped(sample, salary_range, caplog):
    with caplog.at_level(logging.WARNING):
        assert pay_of(sample, salary_range) == ()
    assert "placeholder" in caplog.text


@pytest.mark.parametrize(
    "salary_range",
    [
        {"min": 500, "max": 100, "currency": "USD", "interval": "per-hour-wage"},
        {"min": 10, "max": 20, "currency": "dollars", "interval": "per-hour-wage"},
        {"min": "10", "max": 20, "currency": "USD", "interval": "per-hour-wage"},
        {"min": True, "max": 20, "currency": "USD", "interval": "per-hour-wage"},
        {"min": None, "max": None, "currency": "USD", "interval": "per-hour-wage"},
        {"min": 10, "max": 20, "currency": "USD", "interval": "one-time"},
        {"min": 10, "max": 20, "currency": "USD"},
        {"min": float("nan"), "max": 20, "currency": "USD", "interval": "per-hour-wage"},
        "not a dict",
    ],
)
def test_bad_pay_range_is_dropped_but_posting_kept(sample, salary_range, caplog):
    with caplog.at_level(logging.WARNING):
        assert pay_of(sample, salary_range) == ()
    assert "skipped pay range" in caplog.text


def test_missing_salary_range_is_not_logged(sample, caplog):
    with caplog.at_level(logging.WARNING):
        assert pay_of(sample, None) == ()
    assert caplog.text == ""


@pytest.mark.parametrize("country", ["us", "USA", 1, ""])
def test_bad_country_is_ignored(sample, country):
    assert parse([one_job(sample, country=country)], "example")[0].country == ""


def test_null_categories_are_tolerated(sample):
    posting = parse([one_job(sample, categories=None)], "example")[0]
    assert posting.location == ""


def test_falls_back_to_single_location(sample):
    job = one_job(sample, categories={"location": "Austin, TX"})
    assert parse([job], "example")[0].location == "Austin, TX"


def test_bad_job_is_skipped_and_logged(sample, caplog):
    sample[0]["hostedUrl"] = "http://insecure.example/job"
    del sample[1]["text"]
    sample[2]["id"] = None
    sample[3] = "not a dict"
    with caplog.at_level(logging.WARNING):
        postings = parse(sample, "example")
    assert len(postings) == 9
    assert caplog.text.count("skipped posting") == 4


def test_logged_ids_are_capped(sample, caplog):
    job = one_job(sample, id="A" * 5000)
    with caplog.at_level(logging.WARNING):
        assert parse([job], "example") == []
    assert "A" * 100 not in caplog.text


@pytest.mark.parametrize("data", [{}, "text", {"ok": False}, None])
def test_wrong_top_level_shape_raises(data):
    with pytest.raises(SourceError, match="unexpected response shape"):
        parse(data, "example")


@responses.activate
def test_fetch_calls_the_documented_endpoint(sample):
    responses.get(
        API_URL.format(board="example-co"),
        json=sample,
        match=[matchers.query_param_matcher({"mode": "json"})],
    )
    assert len(fetch("example-co")) == 13


@responses.activate
def test_fetch_unknown_board_mentions_eu_instance():
    responses.get(
        API_URL.format(board="nope"),
        json={"ok": False, "error": "Document not found"},
        status=404,
    )
    with pytest.raises(SourceError, match="lever board 'nope' not found.*EU"):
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


def test_posted_is_created_date(by_id, sample):
    raw = next(j for j in sample if j["id"].startswith("3de75f8b"))
    expected = datetime.fromtimestamp(raw["createdAt"] / 1000, tz=UTC).date().isoformat()
    assert by_id["3de75f8b"].posted == expected


@pytest.mark.parametrize("value", [None, "1791821279139", True, -5, 10**20])
def test_bad_created_at_leaves_posted_empty(sample, value):
    assert parse([one_job(sample, createdAt=value)], "example")[0].posted == ""
