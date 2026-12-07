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
from jobscouter.sources.greenhouse import API_URL, fetch, interval_from_title, parse

FIXTURE = Path(__file__).parent / "fixtures" / "greenhouse" / "jobs_sample.json"


@pytest.fixture
def sample() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def by_id(sample) -> dict:
    return {p.source_id: p for p in parse(sample, "example")}


def test_parses_every_posting_in_fixture(sample):
    assert len(parse(sample, "example")) == 7


def test_maps_core_fields(by_id):
    p = by_id["8771512002"]
    assert p.uid == "greenhouse:8771512002"
    assert p.source == "greenhouse"
    assert p.company == "GitLab"
    assert p.title == "Backend Engineer, GitLab Orbit"
    assert p.url == "https://job-boards.greenhouse.io/gitlab/jobs/8771512002"
    assert p.location == "Remote, Canada; Remote, United States"


def test_annual_range_from_title(by_id):
    (pay,) = by_id["8771512002"].pay
    assert (pay.min, pay.max, pay.currency) == (115200.0, 162000.0, "USD")
    assert pay.interval is PayInterval.YEAR
    assert pay.label == "United States Salary Range"
    assert pay.interval_guessed is False


def test_identical_ranges_are_deduplicated(by_id):
    (pay,) = by_id["8374941"].pay
    assert (pay.min, pay.max) == (212000.0, 265000.0)


def test_vague_title_with_large_amount_is_guessed_annual(by_id):
    (pay,) = by_id["8374941"].pay
    assert pay.interval is PayInterval.YEAR
    assert pay.interval_guessed is True


def test_vague_title_with_small_amount_is_guessed_hourly(by_id):
    (pay,) = by_id["8431597"].pay
    assert (pay.max, pay.interval, pay.interval_guessed) == (48.0, PayInterval.HOUR, True)


def test_hourly_title(by_id):
    (pay,) = by_id["6174190004"].pay
    assert (pay.max, pay.interval, pay.interval_guessed) == (26.96, PayInterval.HOUR, False)


def test_monthly_title_and_other_currency(by_id):
    (pay,) = by_id["8336590"].pay
    assert (pay.currency, pay.interval) == ("MXN", PayInterval.MONTH)


def test_yearly_title(by_id):
    (pay,) = by_id["6572669"].pay
    assert (pay.min, pay.max, pay.interval) == (320000.0, 400000.0, PayInterval.YEAR)


def test_no_structured_pay_gives_empty_tuple(by_id):
    assert by_id["8138044"].pay == ()


def test_description_is_plain_text(by_id):
    for p in by_id.values():
        assert "<" not in p.description
        assert "&lt;" not in p.description
        assert "&amp;" not in p.description
    assert by_id["8771512002"].description.startswith("GitLab is the intelligent orchestration")


@pytest.mark.parametrize(
    ("job_id", "expected"),
    [
        ("8771512002", True),
        ("8374941", True),
        ("8336590", True),
        ("6174190004", None),
        ("8138044", None),
    ],
)
def test_remote_detection(by_id, job_id, expected):
    assert by_id[job_id].remote is expected


@pytest.mark.parametrize(
    ("title", "amount", "expected"),
    [
        ("Hourly Base Pay Range:", 30, (PayInterval.HOUR, False)),
        ("Mexico Monthly Pay Range", 150000, (PayInterval.MONTH, False)),
        ("Weekly stipend", 900, (PayInterval.WEEK, False)),
        ("Daily rate", 500, (PayInterval.DAY, False)),
        ("Canada Annual Pay Range", 100000, (PayInterval.YEAR, False)),
        ("The reasonably estimated yearly salary is:", 1, (PayInterval.YEAR, False)),
        ("United States Salary Range", 100000, (PayInterval.YEAR, False)),
        ("Pay Range", 999, (PayInterval.HOUR, True)),
        ("Pay Range", 1000, (PayInterval.YEAR, True)),
        ("Internship", 46, (PayInterval.HOUR, True)),
        ("", 120000, (PayInterval.YEAR, True)),
        ("Datadog pay", 120000, (PayInterval.YEAR, True)),
    ],
)
def test_interval_from_title(title, amount, expected):
    assert interval_from_title(title, amount) == expected


def test_bad_job_is_skipped_and_logged(sample, caplog):
    sample["jobs"][0]["absolute_url"] = "http://insecure.example/job"
    del sample["jobs"][1]["title"]
    sample["jobs"][2]["id"] = None
    with caplog.at_level(logging.WARNING):
        postings = parse(sample, "example")
    assert len(postings) == 4
    assert caplog.text.count("skipped posting") == 3


@pytest.mark.parametrize(
    "bad_range",
    [
        {"min_cents": 500, "max_cents": 100, "currency_type": "USD", "title": "Pay Range"},
        {"min_cents": 100, "max_cents": 500, "currency_type": "dollars", "title": "Pay Range"},
        {"min_cents": "100", "max_cents": 500, "currency_type": "USD", "title": "Pay Range"},
        {"min_cents": True, "max_cents": 500, "currency_type": "USD", "title": "Pay Range"},
        {"min_cents": None, "max_cents": None, "currency_type": "USD", "title": "Pay Range"},
        "not a dict",
    ],
)
def test_bad_pay_range_is_dropped_but_posting_kept(sample, bad_range, caplog):
    job = sample["jobs"][0]
    job["pay_input_ranges"] = [bad_range, *job["pay_input_ranges"]]
    with caplog.at_level(logging.WARNING):
        posting = parse({"jobs": [job]}, "example")[0]
    assert len(posting.pay) == 1
    assert "skipped pay range" in caplog.text


def test_one_sided_range_is_kept(sample):
    job = sample["jobs"][0]
    job["pay_input_ranges"] = [
        {"min_cents": None, "max_cents": 5000000, "currency_type": "USD", "title": "Annual"}
    ]
    (pay,) = parse({"jobs": [job]}, "example")[0].pay
    assert (pay.min, pay.max) == (None, 50000.0)


def test_missing_company_name_falls_back_to_token(sample):
    job = copy.deepcopy(sample["jobs"][0])
    del job["company_name"]
    assert parse({"jobs": [job]}, "example-co")[0].company == "example-co"


def test_null_metadata_and_location_are_tolerated(sample):
    job = sample["jobs"][0]
    job["metadata"] = None
    job["location"] = None
    posting = parse({"jobs": [job]}, "example")[0]
    assert posting.location == ""
    assert posting.remote is None


@pytest.mark.parametrize("data", [[], "text", {"no_jobs": []}, {"jobs": "nope"}])
def test_wrong_top_level_shape_raises(data):
    with pytest.raises(SourceError, match="unexpected response shape"):
        parse(data, "example")


@responses.activate
def test_fetch_calls_the_documented_endpoint(sample):
    responses.get(
        API_URL.format(board="example-co"),
        json=sample,
        match=[matchers.query_param_matcher({"content": "true", "pay_transparency": "true"})],
    )
    assert len(fetch("example-co")) == 7


@responses.activate
def test_fetch_unknown_board_raises_clear_error():
    responses.get(
        API_URL.format(board="nope"), json={"status": 404, "error": "Job not found"}, status=404
    )
    with pytest.raises(SourceError, match="greenhouse board 'nope' not found"):
        fetch("nope")


@responses.activate
def test_fetch_server_error_raises():
    responses.get(API_URL.format(board="example-co"), status=503)
    with pytest.raises(SourceError, match="HTTP 503"):
        fetch("example-co")


@responses.activate
def test_fetch_non_json_raises():
    responses.get(API_URL.format(board="example-co"), body="<html>oops</html>")
    with pytest.raises(SourceError, match="not valid JSON"):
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


def test_logged_ids_are_capped(sample, caplog):
    job = sample["jobs"][0]
    job["id"] = {"junk": "A" * 5000}
    with caplog.at_level(logging.WARNING):
        assert parse({"jobs": [job]}, "example") == []
    assert "skipped posting" in caplog.text
    assert "A" * 100 not in caplog.text


def test_company_url_is_the_board_page(by_id):
    assert by_id["8771512002"].company_url == "https://job-boards.greenhouse.io/example"


def test_posted_is_first_published_date(by_id):
    assert by_id["8771512002"].posted == "2026-10-23"


@pytest.mark.parametrize("value", [None, "", "not a date", 12345])
def test_bad_first_published_leaves_posted_empty(sample, value):
    job = sample["jobs"][0]
    job["first_published"] = value
    assert parse({"jobs": [job]}, "example")[0].posted == ""
