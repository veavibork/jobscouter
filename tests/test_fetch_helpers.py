import pytest

from jobscouter.sources._fetch import epoch_ms_date, utc_date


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
