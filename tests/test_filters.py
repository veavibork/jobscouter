import pytest

from jobscouter.config import Filters
from jobscouter.filters import (
    Flag,
    annual_top,
    apply_filters,
    classify_us_location,
    phrase_matcher,
)
from jobscouter.location import says_remote
from jobscouter.posting import Pay, PayInterval, Posting

YEAR, HOUR, MONTH = PayInterval.YEAR, PayInterval.HOUR, PayInterval.MONTH


def usd(low, high, interval=YEAR, guessed=False, currency="USD"):
    return Pay(min=low, max=high, currency=currency, interval=interval, interval_guessed=guessed)


def posting(n=1, **overrides) -> Posting:
    fields = {
        "source": "greenhouse",
        "source_id": str(n),
        "company": "Example Co",
        "title": "Data Analyst",
        "url": f"https://example.com/jobs/{n}",
        "location": "Remote, United States",
        "remote": True,
        "description": "Analyze things.",
        "pay": (usd(110000, 140000),),
    }
    fields.update(overrides)
    return Posting(**fields)


def filters(**sections) -> Filters:
    base = {
        "salary": {"require_listed": True, "currency": "USD", "min_annual": 100000},
        "location": {"remote_only": True, "countries": ["US"]},
        "titles": {"include_any": [], "exclude_any": []},
        "description": {"exclude_any": []},
    }
    for name, values in sections.items():
        base[name] = {**base[name], **values}
    return Filters.model_validate(base)


def run(p, f=None, known=frozenset()):
    return apply_filters([p], f or filters(), known)


def kept(p, f=None, known=frozenset()):
    result = run(p, f, known)
    assert not result.dropped, result.dropped
    return result.kept[0]


def dropped(p, f=None, known=frozenset()):
    result = run(p, f, known)
    assert not result.kept, result.kept
    return result.dropped[0]


# Step 1: state


def test_known_posting_is_dropped():
    assert dropped(posting(), known={"greenhouse:1"}).rule == "already seen"


def test_duplicate_in_same_run_is_dropped():
    result = apply_filters([posting(), posting()], filters(), frozenset())
    assert len(result.kept) == 1
    assert result.dropped[0].rule == "duplicate"


# Step 2: salary


@pytest.mark.parametrize(
    ("pay", "expected"),
    [
        (usd(100000, 120000), 120000),
        (usd(None, 90000), 90000),
        (usd(95000, None), 95000),
        (usd(50, 60, HOUR), 124800),
        (usd(9000, 10000, MONTH), 120000),
        (usd(1000, 2000, PayInterval.WEEK), 104000),
        (usd(400, 500, PayInterval.DAY), 130000),
    ],
)
def test_annual_top(pay, expected):
    assert annual_top(pay) == expected


def test_range_whose_top_meets_minimum_is_kept():
    m = kept(posting(pay=(usd(90000, 100000),)))
    assert m.flags == ()
    assert m.best_annual == 100000


def test_range_whose_top_is_below_minimum_is_dropped():
    d = dropped(posting(pay=(usd(80000, 99999),)))
    assert d.rule == "salary"
    assert "99,999" in d.reason


def test_hourly_pay_is_annualized_before_comparing():
    assert kept(posting(pay=(usd(45, 50, HOUR),))).best_annual == 104000
    assert dropped(posting(pay=(usd(40, 45, HOUR),))).rule == "salary"


def test_any_matching_range_is_enough():
    m = kept(posting(pay=(usd(60000, 80000), usd(120000, 150000))))
    assert m.best_annual == 150000


def test_no_pay_dropped_when_required():
    assert dropped(posting(pay=())).rule == "salary"


def test_no_pay_kept_and_flagged_when_not_required():
    m = kept(posting(pay=()), filters(salary={"require_listed": False}))
    assert m.flags == (Flag.PAY_NOT_LISTED,)
    assert m.best_annual is None


def test_other_currency_only_counts_as_not_listed():
    eur = (usd(200000, 250000, currency="EUR"),)
    assert dropped(posting(pay=eur)).rule == "salary"
    m = kept(posting(pay=eur), filters(salary={"require_listed": False}))
    assert m.flags == (Flag.PAY_NOT_LISTED,)


def test_low_pay_dropped_even_when_listing_not_required():
    f = filters(salary={"require_listed": False})
    assert dropped(posting(pay=(usd(50000, 60000),)), f).rule == "salary"


def test_zero_minimum_keeps_any_listed_pay():
    assert kept(posting(pay=(usd(1, 2),)), filters(salary={"min_annual": 0}))


def test_confident_guess_above_ambiguous_zone_is_not_flagged():
    m = kept(posting(pay=(usd(150000, 200000, guessed=True),)))
    assert (m.flags, m.best_annual) == ((), 200000)


def test_confident_hourly_guess_below_ambiguous_zone_is_not_flagged():
    m = kept(posting(pay=(usd(55, 60, HOUR, guessed=True),)))
    assert (m.flags, m.best_annual) == ((), 124800)


def test_ambiguous_guess_passes_on_smallest_qualifying_reading():
    m = kept(posting(pay=(usd(10000, 12000, guessed=True),)))
    assert m.flags == (Flag.PAY_INTERVAL_GUESSED,)
    assert m.best_annual == 144000


def test_ambiguous_guess_can_pass_as_weekly():
    m = kept(posting(pay=(usd(4000, 5000, guessed=True),)))
    assert (m.flags, m.best_annual) == ((Flag.PAY_INTERVAL_GUESSED,), 260000)


def test_ambiguous_guess_failing_every_reading_is_dropped():
    assert dropped(posting(pay=(usd(1000, 1500, guessed=True),))).rule == "salary"


def test_ambiguous_zone_only_applies_to_guesses():
    assert dropped(posting(pay=(usd(10000, 12000),))).rule == "salary"


def test_guess_not_flagged_when_a_confident_range_also_passes():
    pay = (usd(10000, 12000, guessed=True), usd(120000, 130000))
    assert kept(posting(pay=pay)).flags == ()


# Step 3: location


@pytest.mark.parametrize("remote", [False, None])
def test_remote_only_drops_not_remote_and_unknown(remote):
    assert dropped(posting(remote=remote, location="Austin, TX")).rule == "location"


@pytest.mark.parametrize(
    "location",
    [
        "United States",
        "United States of America",
        "US",
        "USA",
        "U.S.",
        "San Francisco, CA • New York, NY • United States",
        "Austin; New York City; United States",
        "US / Canada",
        "New York | United States",
    ],
)
def test_unknown_remote_with_the_us_listed_alone_is_kept_and_flagged(location):
    m = kept(posting(remote=None, location=location))
    assert Flag.REMOTE_UNCLEAR in m.flags


@pytest.mark.parametrize(
    "location",
    [
        "Costa Mesa, California, United States",
        "New York, NY, USA",
        "US-CA-Menlo Park",
        "United States - Illinois - Abbott Park",
        "",
    ],
)
def test_unknown_remote_with_a_us_address_is_still_dropped(location):
    d = dropped(posting(remote=None, location=location))
    assert (d.rule, d.reason) == ("location", "remote status unknown")


@pytest.mark.parametrize(
    "location", ["United States Work at Home", "Work at Home - Wisconsin", "Work From Home, US"]
)
def test_unknown_remote_that_says_work_at_home_counts_as_remote(location):
    m = kept(posting(remote=None, location=location))
    assert Flag.REMOTE_UNCLEAR not in m.flags


def test_work_from_home_abroad_is_still_outside_the_us():
    d = dropped(posting(remote=None, location="Work from home - Netherlands"))
    assert d.rule == "location"
    assert d.reason.startswith("outside the US")


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        ("United States Work at Home", True),
        ("work-from-home, US", True),
        ("Remote", True),
        ("Homestead, FL", False),
        ("Bloomfield, CT", False),
    ],
)
def test_says_remote(location, expected):
    assert says_remote(location) is expected


def test_not_remote_with_the_us_listed_alone_is_still_dropped():
    assert dropped(posting(remote=False, location="United States")).reason == "not remote"


def test_remote_unclear_still_faces_the_hybrid_check():
    p = posting(remote=None, location="United States", description="This is a hybrid role.")
    assert dropped(p).rule == "hybrid"


def test_remote_only_off_keeps_onsite():
    f = filters(location={"remote_only": False})
    assert kept(posting(remote=False, location="New York, NY"), f)


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        ("Remote, United States", True),
        ("United States - Remote", True),
        ("New York, New York, USA", True),
        ("Remote - US", True),
        ("San Francisco, CA • New York, NY • United States", True),
        ("Seattle, WA", True),
        ("Washington  DC", True),
        ("Austin, Texas", True),
        ("Remote, Canada; Remote, United States", True),
        ("Santa Fe, New Mexico", True),
        ("Indianapolis, Indiana", True),
        ("Remote, Canada", False),
        ("Remote, South Korea", False),
        ("Paris, France", False),
        ("Mexico City, Mexico", False),
        ("Bangalore, India", False),
        ("Remote - EMEA", False),
        ("SF, NYC, Seattle, Remote", True),
        ("Chicago, Atlanta, Remote", True),
        ("Miami, San Francisco", True),
        ("Bay Area", True),
        ("Santa Fe,  New   Mexico", True),
        ("Remote,  United   Kingdom", False),
        ("Remote, KSA; Remote, UAE", False),
        ("Remote", None),
        ("Remote, North America", None),
        ("Barcelona, Madrid", None),
        ("", None),
        ("N/A", None),
    ],
)
def test_classify_us_location(location, expected):
    assert classify_us_location(location) is expected


def test_foreign_location_is_dropped():
    assert dropped(posting(location="Remote, Canada")).rule == "location"


def test_unclear_location_is_kept_and_flagged():
    m = kept(posting(location="Remote"))
    assert m.flags == (Flag.LOCATION_UNCLEAR,)


def test_no_country_filter_skips_country_check():
    f = filters(location={"countries": []})
    assert kept(posting(location="Remote, Canada"), f).flags == ()


# Step 3b: hybrid or in-office


def test_stated_office_requirement_is_dropped():
    p = posting(description="Great team. The role is hybrid, with two days a week in the office.")
    d = dropped(p)
    assert d.rule == "hybrid"
    assert d.reason.startswith("not fully remote: The role is hybrid")


def test_possible_office_requirement_is_kept_and_flagged():
    p = posting(description="Candidates must be willing to relocate to Boston.")
    assert kept(p).flags == (Flag.POSSIBLY_HYBRID,)


def test_hybrid_check_is_off_when_remote_is_not_required():
    f = filters(location={"remote_only": False})
    p = posting(description="The role is hybrid, with two days a week in the office.")
    assert kept(p, f).flags == ()


@pytest.mark.parametrize(
    ("location", "country", "expected"),
    [
        ("London", "GB", False),
        ("North America", "US", True),
        ("Remote", "", None),
        ("Toronto; New York, NY", "CA", True),
        ("Paris, France", "US", False),
    ],
)
def test_country_code_decides_only_when_text_is_unclear(location, country, expected):
    assert classify_us_location(location, country) is expected


def test_foreign_country_code_drops_unclear_location():
    assert dropped(posting(location="London", country="GB")).rule == "location"


def test_us_country_code_clears_unclear_flag():
    assert kept(posting(location="North America", country="US")).flags == ()


# Step 4: titles


@pytest.mark.parametrize(
    ("phrase", "text", "expected"),
    [
        ("engineer", "Senior Engineer", True),
        ("engineer", "Engineering Manager", True),
        ("analyst", "Data Analysts", True),
        ("sales", "Sales Engineer", True),
        ("sales", "Salesforce Administrator", False),
        ("intern", "Internal Tools Engineer", False),
        ("intern", "Software Intern", True),
        ("intern", "Internship", False),
        ("account executive", "Account Executive, AI Sales", True),
        ("account executive", "Account  Executive", True),
        ("account executive", "Accountexecutive", False),
        ("ts/sci", "Requires an active TS/SCI clearance.", True),
        ("c++", "Strong C++ skills", True),
        ("c++", "C++17", False),
    ],
)
def test_phrase_matcher(phrase, text, expected):
    assert bool(phrase_matcher([phrase]).search(text)) is expected


def test_empty_phrase_list_matches_nothing():
    assert phrase_matcher([]) is None


def test_title_include_requires_a_match():
    f = filters(titles={"include_any": ["engineer"]})
    assert kept(posting(title="Engineering Manager"), f)
    d = dropped(posting(title="Product Designer"), f)
    assert (d.rule, d.reason) == ("title", "title matches none of include_any")


def test_title_exclude_drops_and_names_the_phrase():
    f = filters(titles={"exclude_any": ["account executive", "sales"]})
    d = dropped(posting(title="Account Executive, AI Sales"), f)
    assert d.rule == "title"
    assert "Account Executive" in d.reason


def test_exclude_beats_include():
    f = filters(titles={"include_any": ["engineer"], "exclude_any": ["sales"]})
    assert dropped(posting(title="Sales Engineer"), f).rule == "title"


# Step 5: description


def test_description_exclude():
    f = filters(description={"exclude_any": ["security clearance"]})
    d = dropped(posting(description="Must hold a Security Clearance."), f)
    assert d.rule == "description"


def test_description_without_excluded_phrase_is_kept():
    f = filters(description={"exclude_any": ["security clearance"]})
    assert kept(posting(description="Fully remote, no travel."), f)


# Order and reporting


def test_first_failing_rule_is_reported():
    f = filters(titles={"exclude_any": ["sales"]})
    p = posting(pay=(), remote=False, title="Sales Rep")
    assert dropped(p, f).rule == "salary"


def test_flags_combine_in_rule_order():
    f = filters(salary={"require_listed": False})
    assert kept(posting(pay=(), location="Remote"), f).flags == (
        Flag.PAY_NOT_LISTED,
        Flag.LOCATION_UNCLEAR,
    )


def test_input_order_is_preserved():
    result = apply_filters([posting(3), posting(1), posting(2)], filters(), frozenset())
    assert [m.posting.source_id for m in result.kept] == ["3", "1", "2"]
