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
        "pay": (Pay(min=100000, max=130000, currency="USD", interval=PayInterval.YEAR),),
    }
    fields.update(overrides)
    return Posting(**fields)


def test_uid_combines_source_and_id():
    assert make_posting().uid == "greenhouse:123"


def test_posting_is_immutable():
    with pytest.raises(dataclasses.FrozenInstanceError):
        make_posting().title = "changed"


def test_pay_defaults_to_empty():
    base = make_posting()
    fields = {f.name: getattr(base, f.name) for f in dataclasses.fields(base) if f.name != "pay"}
    assert Posting(**fields).pay == ()


def test_pay_list_is_stored_as_tuple():
    usd = Pay(min=1, max=2, currency="USD", interval=PayInterval.HOUR)
    assert make_posting(pay=[usd]).pay == (usd,)


def test_pay_entries_must_be_pay():
    with pytest.raises(TypeError, match="Pay"):
        make_posting(pay=({"min": 1},))


def test_pay_label_and_guess_flag_default():
    pay = Pay(min=1, max=2, currency="USD", interval=PayInterval.YEAR)
    assert pay.label == ""
    assert pay.interval_guessed is False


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


@pytest.mark.parametrize("currency", ["usd", "US", "DOLLARS", ""])
def test_pay_currency_must_be_iso_code(currency):
    with pytest.raises(ValueError, match="currency"):
        Pay(min=1, max=2, currency=currency, interval=PayInterval.YEAR)


@pytest.mark.parametrize("source_id", ["12-->", "a b", "x\ny", "a/b", "<x>", "a" * 129])
def test_source_id_must_be_marker_safe(source_id):
    with pytest.raises(ValueError, match="source_id"):
        make_posting(source_id=source_id)


@pytest.mark.parametrize(
    "source_id", ["8771512002", "3f2c1a9e-55aa-4c1e-9f00-1234567890ab", "a.b_c"]
)
def test_normal_source_ids_are_accepted(source_id):
    assert make_posting(source_id=source_id).source_id == source_id


@pytest.mark.parametrize("source", ["Greenhouse", "green house", "gh:1", "", "greenhouse\n"])
def test_source_name_must_be_simple(source):
    with pytest.raises(ValueError, match="source"):
        make_posting(source=source)


def test_company_url_is_optional():
    assert make_posting().company_url == ""


@pytest.mark.parametrize("url", ["http://example.com", "javascript:alert(1)"])
def test_company_url_must_be_https_when_set(url):
    with pytest.raises(ValueError, match="company_url"):
        make_posting(company_url=url)


def test_country_is_optional():
    assert make_posting().country == ""


@pytest.mark.parametrize("country", ["US", "GB", "MT"])
def test_country_accepts_two_letter_codes(country):
    assert make_posting(country=country).country == country


@pytest.mark.parametrize("country", ["us", "USA", "U", "1A", "US\n"])
def test_country_must_be_two_uppercase_letters(country):
    with pytest.raises(ValueError, match="country"):
        make_posting(country=country)


def test_posted_is_optional():
    assert make_posting().posted == ""


def test_posted_accepts_iso_date():
    assert make_posting(posted="2026-11-20").posted == "2026-11-20"


@pytest.mark.parametrize("posted", ["2026-13-01", "20-11-2026", "2026-11-20T10:00:00", "yesterday"])
def test_posted_must_be_iso_date(posted):
    with pytest.raises(ValueError, match="posted"):
        make_posting(posted=posted)


def test_future_posted_date_is_accepted():
    assert make_posting(posted="2099-01-01").posted == "2099-01-01"
