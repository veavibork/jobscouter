import time

import pytest

from jobscouter.posting import Posting
from jobscouter.workplace import STRONG, WEAK, check_workplace


def posting(description="", location="Remote, US") -> Posting:
    return Posting(
        source="greenhouse",
        source_id="1",
        company="Acme",
        title="Business Systems Engineer",
        url="https://example.com/jobs/1",
        location=location,
        remote=True,
        description=description,
    )


@pytest.mark.parametrize(
    "text",
    [
        "This is a hybrid role requiring a minimum of 3 days per week in our San Francisco office,"
        " with flexibility for remote work on other days.",
        "Location requirement - Charlotte, NC or nearby - on site at the Customer location in"
        " Charlotte, 5 days a week.",
        "As such, this role requires you to be based within commuting distance of our hubs.",
        "You must be located within commuting distance of our Austin office.",
        "The role is hybrid, with two days a week in the office.",
        "Our team works together in-person 3 days a week.",
        "These occur 3 days per week at one of Acme's offices.",
        "This position is on-site in Denver.",
    ],
)
def test_a_stated_office_requirement_is_strong(text):
    level, evidence = check_workplace(posting("Great team. " + text + " Apply today."))
    assert level == STRONG
    assert evidence in text or text.startswith(evidence.rstrip("…"))


@pytest.mark.parametrize(
    "text",
    [
        "If you live within commuting distance of an Acme office, the role is hybrid and the"
        " in-office expectation is 2 days per week.",
        "Candidates within commuting distance of our SF or NYC office are expected to be onsite"
        " 3 days a week.",
        "There is a preference for this person to be based in Chicago and willing to come into"
        " the office 1-2 days a week.",
        "Candidates must be willing to relocate to Boston.",
    ],
)
def test_conditional_or_vague_wording_is_weak(text):
    level, evidence = check_workplace(posting(text))
    assert level == WEAK
    assert evidence


@pytest.mark.parametrize(
    "text",
    [
        "Our hybrid cloud platform runs anywhere.",
        "We embrace a hybrid work model that fosters in-person collaboration.",
        "Our Approach to Hybrid Working",
        "We sell hybrid infrastructure and hybrid deployments.",
        "Hybrid work is not available for this role; it is fully remote.",
        "While you are welcome to visit Acme offices for team meetings, on-sites, and events,"
        " our expectation is that you would regularly work from home.",
        "Travel roughly once per quarter for customer workshops and team onsites.",
        "Own end-to-end planning and onsite execution for events.",
        "Fully remote position [please disregard the note below in regards to 25% in office].",
        "Catered lunches and drinks when working in offices.",
        "Engage customers onsite and remotely with tailored demos.",
        "Occasional paid travel to our New York office a few times a year.",
        "",
    ],
)
def test_ordinary_remote_wording_is_not_a_hit(text):
    assert check_workplace(posting(text)) == (None, "")


@pytest.mark.parametrize(
    ("location", "level"),
    [
        ("San Francisco, CA (Hybrid)", STRONG),
        ("New York, NY - On-site", STRONG),
        ("US (remote), Boston (hybrid)", WEAK),
        ("Remote - US", None),
    ],
)
def test_location_text_is_checked(location, level):
    assert check_workplace(posting(location=location))[0] == level


def test_the_strongest_sentence_wins():
    text = (
        "We embrace a hybrid work model. This is a hybrid role with 3 days per week in our"
        " Seattle office."
    )
    level, evidence = check_workplace(posting(text))
    assert level == STRONG
    assert evidence.startswith("This is a hybrid role")


def test_evidence_is_plain_and_short():
    text = "This is a hybrid role \x1b[2J" + " with lots of words" * 30 + "."
    level, evidence = check_workplace(posting(text))
    assert level == STRONG
    assert "\x1b" not in evidence
    assert len(evidence) <= 200


def test_long_whitespace_runs_are_fast():
    started = time.perf_counter()
    check_workplace(posting("3" + " " * 60000 + "x"))
    assert time.perf_counter() - started < 1
