import pytest
import requests
import responses

from jobscouter.sources import BoardNotFound, SourceError
from jobscouter.sources._fetch import RETRY_WAITS, epoch_ms_date, get_json, utc_date

URL = "https://api.example.test/board"


def get():
    return get_json("lever", "acme", URL, {})


@responses.activate
@pytest.mark.parametrize(
    "first",
    [
        {"status": 500},
        {"status": 502},
        {"status": 503},
        {"status": 504},
        {"status": 429},
        {"body": requests.ConnectionError("reset")},
    ],
)
def test_a_passing_error_is_retried(first, waits):
    responses.get(URL, **first)
    responses.get(URL, json={"ok": True})
    assert get() == {"ok": True}
    assert len(responses.calls) == 2
    assert waits == [RETRY_WAITS[0]]


@responses.activate
def test_retries_back_off_then_give_up(waits):
    responses.get(URL, status=500)
    with pytest.raises(SourceError, match="HTTP 500"):
        get()
    assert len(responses.calls) == 1 + len(RETRY_WAITS)
    assert waits == list(RETRY_WAITS)
    assert list(RETRY_WAITS) == sorted(RETRY_WAITS)


@responses.activate
@pytest.mark.parametrize(
    ("first", "error"),
    [
        ({"status": 404}, BoardNotFound),
        ({"status": 400}, SourceError),
        ({"status": 403}, SourceError),
        ({"body": requests.ReadTimeout("slow")}, SourceError),
        ({"body": requests.ConnectTimeout("slow")}, SourceError),
    ],
)
def test_lasting_errors_and_timeouts_are_not_retried(first, error, waits):
    responses.get(URL, **first)
    with pytest.raises(error):
        get()
    assert len(responses.calls) == 1
    assert waits == []


@responses.activate
def test_bad_json_is_not_retried(waits):
    responses.get(URL, body="<html>")
    with pytest.raises(SourceError, match="not valid JSON"):
        get()
    assert len(responses.calls) == 1


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-10-23T18:47:07-04:00", "2026-10-23"),
        ("2026-10-23T22:30:00-04:00", "2026-10-24"),
        ("2026-06-25T17:30:54.205+00:00", "2026-06-25"),
        ("2026-06-25", "2026-06-25"),
        ("", ""),
        ("  ", ""),
        ("not a date", ""),
        (None, ""),
        (20261023, ""),
    ],
)
def test_utc_date(value, expected):
    assert utc_date(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1791821279139, "2026-10-12"),
        (0, "1970-01-01"),
        (-1, ""),
        (True, ""),
        ("1791821279139", ""),
        (10**20, ""),
        (None, ""),
    ],
)
def test_epoch_ms_date(value, expected):
    assert epoch_ms_date(value) == expected


def test_future_dates_are_kept():
    assert utc_date("2099-01-01T23:30:00-05:00") == "2099-01-02"
    assert epoch_ms_date(4_102_444_800_000) == "2100-01-01"
