import json
import re
from pathlib import Path

import pytest
import requests
import responses

from jobscouter import links
from jobscouter.sources import ashby, greenhouse, lever, rippling, smartrecruiters, workday

FIXTURES = Path(__file__).parent / "fixtures"
GH_SAMPLE = json.loads((FIXTURES / "greenhouse" / "jobs_sample.json").read_text(encoding="utf-8"))
ASHBY_SAMPLE = json.loads(
    (FIXTURES / "ashby" / "job_board_sample.json").read_text(encoding="utf-8")
)
LEVER_SAMPLE = json.loads((FIXTURES / "lever" / "postings_sample.json").read_text(encoding="utf-8"))
GH_BOARD = json.loads((FIXTURES / "greenhouse" / "board_remote.json").read_text(encoding="utf-8"))
ASHBY_EMPTY = json.loads((FIXTURES / "ashby" / "empty_board.json").read_text(encoding="utf-8"))
GH_JOB = str(GH_SAMPLE["jobs"][0]["id"])
ASHBY_JOB = ASHBY_SAMPLE["jobs"][0]["id"]
NOT_FOUND = {
    greenhouse: {"status": 404, "error": "Job not found"},
    lever: {"ok": False, "error": "Document not found"},
    ashby: {},
}
UUID = "00000000-1111-4222-8333-444444444444"


# Reading a link


@pytest.mark.parametrize(
    ("url", "kind", "source", "board", "job_id"),
    [
        ("https://job-boards.greenhouse.io/acme/jobs/613", "board", "greenhouse", "acme", "613"),
        ("https://boards.greenhouse.io/acme/jobs/123/", "board", "greenhouse", "acme", "123"),
        ("https://job-boards.greenhouse.io/acme", "board", "greenhouse", "acme", ""),
        ("https://boards.greenhouse.io/embed/job_app?for=acme&token=55", "board", "greenhouse", "acme", "55"),  # noqa: E501
        (f"https://jobs.ashbyhq.com/Acme/{UUID}", "board", "ashby", "Acme", UUID),
        (f"https://jobs.ashbyhq.com/acme/{UUID}/application", "board", "ashby", "acme", UUID),
        (f"https://jobs.lever.co/acme/{UUID}/thanks", "board", "lever", "acme", UUID),
        ("https://jobs.lever.co/acme", "board", "lever", "acme", ""),
        ("https://www.acme.io/careers/job/47/x?gh_jid=47", "embedded", "greenhouse", "", "47"),
        (f"https://acme.com/careers?ashby_employment_type=FullTime&ashby_jid={UUID}", "embedded", "ashby", "", UUID),  # noqa: E501
        ("https://acme.wd12.myworkdayjobs.com/en-US/Acme/job/US-Remote/X", "board", "workday", "acme.wd12/Acme", "job/US-Remote/X"),  # noqa: E501
        ("https://Acme.wd1.myworkdayjobs.com/External_Careers", "board", "workday", "acme.wd1/External_Careers", ""),  # noqa: E501
        ("https://acme.wd1.myworkdayjobs.com/fr/Site", "board", "workday", "acme.wd1/Site", ""),
        ("https://wd5.myworkdaysite.com/recruiting/acme/external/job/X", "board", "workday", "acme.wd5/external", "job/X"),  # noqa: E501
        ("https://wd5.myworkdaysite.com/en-US/recruiting/acme/external", "board", "workday", "acme.wd5/external", ""),  # noqa: E501
        ("https://jobs.smartrecruiters.com/Acme/744000164321029-senior-architect", "board", "smartrecruiters", "Acme", "744000164321029"),  # noqa: E501
        ("https://jobs.smartrecruiters.com/Acme/744000164321029", "board", "smartrecruiters", "Acme", "744000164321029"),  # noqa: E501
        ("https://careers.smartrecruiters.com/Acme", "board", "smartrecruiters", "Acme", ""),
        ("https://jobs.smartrecruiters.com/oneclick-ui/company/Acme/publication/x", "smartrecruiters", "", "", ""),  # noqa: E501
        ("https://careers.smartrecruiters.com/", "smartrecruiters", "", "", ""),
        (f"https://ats.rippling.com/Acme/jobs/{UUID}", "board", "rippling", "Acme", UUID),
        (f"https://ats.rippling.com/en-GB/acme/jobs/{UUID}", "board", "rippling", "acme", UUID),
        ("https://ats.rippling.com/acme/jobs", "board", "rippling", "acme", ""),
        ("https://ats.rippling.com/ab/jobs", "board", "rippling", "ab", ""),
        ("https://ats.rippling.com/acme", "rippling", "", "", ""),
        ("https://ats.rippling.com/", "rippling", "", "", ""),
        ("https://acme.wd1.myworkdayjobs.com/", "workday", "", "", ""),
        ("https://wd5.myworkdaysite.com/other/acme/external", "workday", "", "", ""),
        ("https://acme.myworkdayjobs.com/site", "workday", "", "", ""),
        ("https://acme.wd1.myworkdayjobs.com/bad%20site", "workday", "", "", ""),
        ("https://recruiting.ultipro.com/ABC123/JobBoard/x/OpportunityDetail", "other system", "", "", ""),  # noqa: E501
        ("https://www.linkedin.com/jobs/view/1234/", "job site", "", "", ""),
        (f"https://apply.remote.com/jobs/{UUID}", "job site", "", "", ""),
        ("https://www.indeed.com/viewjob?jk=abc", "job site", "", "", ""),
        ("https://acme.com/job-detail/1234567890/", "unknown", "", "", ""),
        ("https://acme-talent.com/contact/", "unknown", "", "", ""),
        ("not a link", "not a link", "", "", ""),
        ("ftp://jobs.lever.co/acme", "not a link", "", "", ""),
    ],
)  # fmt: skip
def test_classify(url, kind, source, board, job_id):
    link = links.classify(url)
    assert (link.kind, link.source, link.board, link.job_id) == (kind, source, board, job_id)


def test_classify_names_the_other_system_and_the_job_site():
    assert "UKG" in links.classify("https://recruiting.ultipro.com/A/JobBoard/b").note
    assert "LinkedIn" in links.classify("https://www.linkedin.com/jobs/view/1/").note


def test_classify_keeps_the_host_of_an_embedded_board():
    assert links.classify("https://careers.acme.io/x?gh_jid=12").host == "acme.io"


def test_board_names_that_are_not_valid_are_unknown():
    assert links.classify("https://jobs.lever.co/<script>/x").kind == "unknown"


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("acme.io", ["acmeio", "acme-io", "acme", "acmeinc", "acmehq"]),
        ("horizon9.ai", ["horizon9ai", "horizon9-ai", "horizon9", "horizon9inc", "horizon9hq"]),
        ("acme.co.uk", ["acme", "acmeinc", "acmehq"]),
    ],
)
def test_guesses_for_an_embedded_board(host, expected):
    assert links.embedded_guesses(host) == expected


# Checking a link live


def board(source, slug, data, status=200):
    responses.get(source.API_URL.format(board=slug), json=data, status=status)


def nothing_else():
    for source, body in NOT_FOUND.items():
        prefix = re.escape(source.API_URL.split("{board}")[0])
        responses.get(re.compile(prefix + ".*"), json=body, status=404)
    responses.get(
        re.compile(re.escape(greenhouse.BOARD_URL.split("{board}")[0]) + ".*"), status=404
    )


def check(url, watched=(), ruled_out=None):
    return links.check(links.classify(url), set(watched), ruled_out or {}, requests.Session())


@responses.activate
def test_live_board_is_to_be_watched():
    board(lever, "acme", LEVER_SAMPLE)
    result = check("https://jobs.lever.co/acme/x")
    assert result.add == ("lever", "acme")
    assert f"{len(LEVER_SAMPLE)} jobs" in result.text


@responses.activate
def test_greenhouse_board_shows_its_display_name():
    board(greenhouse, "acme", GH_SAMPLE)
    responses.get(greenhouse.BOARD_URL.format(board="acme"), json=GH_BOARD)
    result = check("https://job-boards.greenhouse.io/acme/jobs/1")
    assert GH_BOARD["name"].strip() in result.text


@responses.activate
def test_board_with_no_jobs_is_watched_too():
    board(ashby, "acme", ASHBY_EMPTY)
    result = check(f"https://jobs.ashbyhq.com/acme/{UUID}")
    assert result.add == ("ashby", "acme")
    assert "0 jobs" in result.text


@responses.activate
def test_gone_board_is_not_added():
    nothing_else()
    result = check("https://job-boards.greenhouse.io/acme/jobs/1")
    assert result.add is None
    assert "no longer exists" in result.text


@responses.activate
def test_board_that_cannot_be_checked_is_not_added():
    responses.get(lever.API_URL.format(board="acme"), status=500)
    result = check("https://jobs.lever.co/acme")
    assert result.add is None
    assert "couldn't check" in result.text


def test_watched_or_ruled_out_boards_are_skipped_without_a_request():
    watched = check("https://jobs.ashbyhq.com/ACME/x", watched={("ashby", "acme")})
    ruled = check("https://jobs.lever.co/acme", ruled_out={("lever", "acme"): "an agency"})
    assert (watched.add, ruled.add) == (None, None)
    assert "already watched" in watched.text
    assert "ruled out in boards.csv (an agency)" in ruled.text


@responses.activate
def test_embedded_board_confirmed_by_its_job():
    nothing_else()
    board(greenhouse, "acmeinc", GH_SAMPLE)
    responses.get(greenhouse.BOARD_URL.format(board="acmeinc"), json=GH_BOARD)
    result = check(f"https://www.acme.io/careers?gh_jid={GH_JOB}")
    assert result.add == ("greenhouse", "acmeinc")
    assert "confirmed" in result.text


@responses.activate
def test_embedded_ashby_board_confirmed_by_its_job():
    nothing_else()
    board(ashby, "acme", ASHBY_SAMPLE)
    result = check(f"https://acme.com/careers?ashby_jid={ASHBY_JOB}")
    assert result.add == ("ashby", "acme")
    assert "confirmed" in result.text


@responses.activate
def test_embedded_board_without_the_job_is_a_guess():
    nothing_else()
    board(greenhouse, "acme", GH_SAMPLE)
    responses.get(greenhouse.BOARD_URL.format(board="acme"), json=GH_BOARD)
    result = check("https://acme.com/careers?gh_jid=999")
    assert result.add == ("greenhouse", "acme")
    assert "name guessed" in result.text


@responses.activate
def test_embedded_board_not_found_says_what_to_do():
    nothing_else()
    result = check(f"https://acme.com/careers?ashby_jid={UUID}")
    assert result.add is None
    assert "jobs.ashbyhq.com" in result.text


@responses.activate
def test_embedded_board_already_watched_is_skipped():
    nothing_else()
    board(ashby, "acme", ASHBY_SAMPLE)
    result = check(f"https://acme.com/careers?ashby_jid={ASHBY_JOB}", watched={("ashby", "acme")})
    assert result.add is None
    assert "already watched" in result.text


WD_LIST = json.loads((FIXTURES / "workday" / "jobs_list.json").read_text(encoding="utf-8"))
WD_URL = workday.LIST_URL.format(company="acme", server="wd1", site="Ext")
WD_LINK = "https://acme.wd1.myworkdayjobs.com/en-US/Ext/job/US-Remote/Analyst_R1"


@responses.activate
def test_live_workday_board_is_added_with_one_request():
    responses.post(WD_URL, json=WD_LIST)
    result = check(WD_LINK)
    assert result.add == ("workday", "acme.wd1/Ext")
    assert result.text == f"workday:acme.wd1/Ext ({WD_LIST['total']} jobs): added to the watchlist"
    assert len(responses.calls) == 1


@responses.activate
@pytest.mark.parametrize("status", [404, 422])
def test_missing_workday_board_is_gone(status):
    responses.post(WD_URL, json={"errorCode": "S21"}, status=status)
    result = check(WD_LINK)
    assert result.add is None
    assert "no longer exists" in result.text


@responses.activate
def test_workday_board_that_fails_is_not_added():
    responses.post(WD_URL, status=400)
    result = check(WD_LINK)
    assert result.add is None
    assert "couldn't check" in result.text


def test_watched_workday_board_is_skipped_without_a_request():
    result = check(WD_LINK, watched={("workday", "acme.wd1/ext")})
    assert result.add is None
    assert "already watched" in result.text


RIP_URL = rippling.LIST_URL.format(board="acme")
RIP_LINK = f"https://ats.rippling.com/acme/jobs/{UUID}"


@responses.activate
def test_live_rippling_board_is_added_with_one_request():
    responses.get(RIP_URL, json={"items": [], "totalItems": 7, "totalPages": 7})
    result = check(RIP_LINK)
    assert result.add == ("rippling", "acme")
    assert result.text == "rippling:acme (7 jobs): added to the watchlist"
    assert len(responses.calls) == 1


@responses.activate
def test_missing_rippling_board_is_gone():
    responses.get(RIP_URL, json={"error_code": "RESOURCE_NOT_FOUND"}, status=404)
    result = check(RIP_LINK)
    assert result.add is None
    assert "no longer exists" in result.text


SR_URL = smartrecruiters.LIST_URL.format(board="Acme")
SR_LINK = "https://jobs.smartrecruiters.com/Acme/744000164321029-architect"


def sr_page(total):
    return {"offset": 0, "limit": 1, "totalFound": total, "content": []}


@responses.activate
def test_live_smartrecruiters_board_is_added_with_one_request():
    responses.get(SR_URL, json=sr_page(82))
    result = check(SR_LINK)
    assert result.add == ("smartrecruiters", "Acme")
    assert result.key == ("smartrecruiters", "acme")
    assert result.text == "smartrecruiters:Acme (82 jobs): added to the watchlist"
    assert len(responses.calls) == 1


@responses.activate
def test_smartrecruiters_board_is_not_added_when_turned_off():
    link = links.classify(SR_LINK)
    result = links.check(link, set(), {}, requests.Session(), off={"smartrecruiters"})
    assert result.add is None
    assert result.key == ("smartrecruiters", "acme")
    assert "use_smartrecruiters: true" in result.text
    assert len(responses.calls) == 0


@responses.activate
def test_empty_smartrecruiters_board_is_not_added():
    responses.get(SR_URL, json=sr_page(0))
    result = check(SR_LINK)
    assert result.add is None
    assert "no open jobs, or the company name is wrong" in result.text


@responses.activate
def test_smartrecruiters_board_that_fails_is_not_added():
    responses.get(SR_URL, status=500)
    result = check(SR_LINK)
    assert result.add is None
    assert "couldn't check" in result.text


def test_watched_smartrecruiters_board_is_skipped_without_a_request():
    result = check(SR_LINK, watched={("smartrecruiters", "acme")})
    assert result.add is None
    assert "already watched" in result.text


@pytest.mark.parametrize(
    ("url", "words"),
    [
        ("https://acme.wd1.myworkdayjobs.com/", "Workday link without a career site"),
        ("https://careers.smartrecruiters.com/", "SmartRecruiters link without a company"),
        ("https://ats.rippling.com/acme", "Rippling link without a board"),
        ("https://www.linkedin.com/jobs/view/1/", "company's own"),
        ("https://acme.com/job-detail/1/", "no job board"),
        ("nonsense", "not a web link"),
    ],
)
def test_links_without_a_board_say_why(url, words):
    result = check(url)
    assert result.add is None
    assert words in result.text


@responses.activate
def test_untrusted_display_name_is_flattened():
    board(greenhouse, "acme", GH_SAMPLE)
    responses.get(greenhouse.BOARD_URL.format(board="acme"), json={"name": "Acme\n# Fake heading"})
    result = check("https://job-boards.greenhouse.io/acme")
    assert "\n" not in result.text
