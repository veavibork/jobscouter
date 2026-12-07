import dataclasses

import pytest

from jobscouter.posting import Pay, PayInterval, Posting


def make_posting(**overrides) -> Posting:
    fields = {
        "source": "greenhouse",
        "source_id": "123",
        "company": "Example Co",
        "title": "Data Analyst",
        "url": "https://example.com/jobs/123",
        "location": "Remote, US",
        "remote": True,
        "description": "Do analysis.",
        "pay": Pay(min=100000, max=130000, currency="USD", interval=PayInterval.YEAR),
    }
    fields.update(overrides)
    return Posting(**fields)


def test_uid_combines_source_and_id():
    assert make_posting().uid == "greenhouse:123"


def test_posting_is_immutable():
    with pytest.raises(dataclasses.FrozenInstanceError):
        make_posting().title = "changed"


def test_pay_is_optional():
    assert make_posting(pay=None).pay is None


@pytest.mark.parametrize("field", ["source", "source_id", "company", "title", "url"])
def test_required_text_fields_cannot_be_blank(field):
    with pytest.raises(ValueError, match=field):
        make_posting(**{field: "  "})


@pytest.mark.parametrize("url", ["http://example.com", "javascript:alert(1)", "example.com"])
def test_url_must_be_https(url):
    with pytest.raises(ValueError, match="https"):
        make_posting(url=url)


def test_pay_accepts_one_sided_range():
    assert Pay(min=None, max=90, currency="USD", interval=PayInterval.HOUR).max == 90


@pytest.mark.parametrize(
    ("low", "high", "message"),
    [
        (None, None, "at least one"),
        (-1, 10, "negative"),
        (200, 100, "greater than max"),
    ],
)
def test_pay_rejects_bad_ranges(low, high, message):
    with pytest.raises(ValueError, match=message):
        Pay(min=low, max=high, currency="USD", interval=PayInterval.YEAR)
