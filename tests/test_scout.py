import copy
import json
from pathlib import Path

import pytest
import responses

from jobscouter.cli import main
from jobscouter.sources import greenhouse, lever, rippling, smartrecruiters, workday

FIXTURES = Path(__file__).parent / "fixtures"
GH_SAMPLE = json.loads((FIXTURES / "greenhouse" / "jobs_sample.json").read_text(encoding="utf-8"))
FILTERS = """\
salary:
  require_listed: false
  currency: USD
  min_annual: 0
location:
  remote_only: false
  countries: []
titles:
  include_any: [engineer]
  exclude_any: [intern]
description:
  exclude_any: []
"""


def gh_board(*titles):
    jobs = []
    for i, title in enumerate(titles, start=1):
        job = copy.deepcopy(GH_SAMPLE["jobs"][0])
        job.update(id=1000 + i, title=title)
        jobs.append(job)
    return {"jobs": jobs, "meta": {"total": len(jobs)}}


def serve(slug, data, status=200):
    responses.get(greenhouse.API_URL.format(board=slug), json=data, status=status)


@pytest.fixture
def home(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    (config / "filters.yml").write_text(FILTERS, encoding="utf-8")
    return tmp_path


def watch(home, text):
    (home / "config" / "watchlist.yml").write_text(text, encoding="utf-8")


def scout(home):
    return main(["scout", "--home", str(home)])


@responses.activate
def test_scout_asks_rippling_only_for_wanted_details(home, capsys):
    place = {"name": "Remote (US)", "countryCode": "US", "workplaceType": "REMOTE"}
    wanted, other = "00000000-1111-4222-8333-444444444444", "00000000-1111-4222-8333-444444444445"
    jobs = [
        {"id": wanted, "name": "Data Engineer", "locations": [place]},
        {"id": other, "name": "Designer", "locations": [place]},
    ]
    responses.get(rippling.LIST_URL.format(board="acme"), json={"items": jobs, "totalPages": 1})
    detail = {"description": {"role": "<p>Build.</p>"}}
    responses.get(rippling.DETAIL_URL.format(board="acme", job_id=wanted), json=detail)
    watch(home, "rippling: [acme]\n")
    assert scout(home) == 0
    assert "rippling:acme: 2 jobs, 1 match" in capsys.readouterr().out
    assert len(responses.calls) == 2


@responses.activate
def test_scout_asks_smartrecruiters_only_for_wanted_details(home, capsys):
    place = {"fullLocation": "Austin, TX, United States", "country": "us", "remote": True}
    jobs = [
        {"id": "1", "name": "Data Engineer", "location": place},
        {"id": "2", "name": "Designer", "location": place},
    ]
    url = smartrecruiters.LIST_URL.format(board="acme")
    responses.get(url, json={"totalFound": 2, "content": jobs})
    detail = {"jobAd": {"sections": {"jobDescription": {"title": "Job", "text": "<p>Build.</p>"}}}}
    responses.get(url + "/1", json=detail)
    watch(home, "smartrecruiters: [acme]\nuse_smartrecruiters: true\n")
    assert scout(home) == 0
    assert "smartrecruiters:acme: 2 jobs, 1 match" in capsys.readouterr().out
    assert len(responses.calls) == 2


@responses.activate
def test_scout_asks_workday_only_for_wanted_details(home, capsys):
    jobs = [
        {
            "title": "Data Engineer",
            "externalPath": "/job/US/Data-Engineer_R1",
            "locationsText": "US",
        },
        {"title": "Designer", "externalPath": "/job/US/Designer_R2", "locationsText": "US"},
    ]
    responses.post(
        workday.LIST_URL.format(company="acme", server="wd5", site="Ext"),
        json={"total": 2, "jobPostings": jobs},
    )
    detail = {"jobPostingInfo": {"location": "Remote - US", "jobDescription": "<p>Build.</p>"}}
    responses.get(
        "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Ext/job/US/Data-Engineer_R1", json=detail
    )
    watch(home, "workday: [acme.wd5/Ext]\n")
    assert scout(home) == 0
    assert "workday:acme.wd5/Ext: 2 jobs, 1 match" in capsys.readouterr().out
    assert [c.request.method for c in responses.calls] == ["POST", "GET"]


@responses.activate
def test_scout_reports_jobs_and_matches_per_board(home, capsys):
    serve("acme", gh_board("Backend Engineer", "Data Engineer", "Engineering Intern", "Designer"))
    watch(home, "greenhouse: [acme]\n")
    assert scout(home) == 0
    out = capsys.readouterr().out
    assert "greenhouse:acme: 4 jobs, 2 match" in out
    assert "Backend Engineer" in out
    assert "Data Engineer" in out
    assert "Designer" not in out


@responses.activate
def test_scout_shows_why_postings_were_dropped(home, capsys):
    serve("acme", gh_board("Engineering Intern", "Designer"))
    watch(home, "greenhouse: [acme]\n")
    assert scout(home) == 0
    assert "2 jobs, 0 match; dropped: title 2" in capsys.readouterr().out


@responses.activate
def test_boards_with_more_matches_come_first(home, capsys):
    serve("one", gh_board("Engineer", "Designer"))
    serve("two", gh_board("Engineer", "Data Engineer"))
    watch(home, "greenhouse: [one, two]\n")
    assert scout(home) == 0
    out = capsys.readouterr().out
    assert out.index("greenhouse:two") < out.index("greenhouse:one")
    assert "- Boards with no matches: 0" in out


@responses.activate
def test_boards_with_no_matches_are_counted(home, capsys):
    serve("one", gh_board("Designer"))
    serve("two", gh_board("Engineer"))
    watch(home, "greenhouse: [one, two]\n")
    assert scout(home) == 0
    assert "- Boards with no matches: 1" in capsys.readouterr().out


@responses.activate
def test_gone_and_failed_boards_are_reported(home, capsys):
    serve("gone", {"status": 404, "error": "Job not found"}, status=404)
    responses.get(lever.API_URL.format(board="down"), status=500)
    watch(home, "greenhouse: [gone]\nlever: [down]\n")
    assert scout(home) == 0
    out = capsys.readouterr().out
    assert "greenhouse:gone: no longer exists" in out
    assert "lever:down: couldn't check" in out


@responses.activate
def test_scout_changes_no_files(home, capsys):
    serve("acme", gh_board("Engineer"))
    watch(home, "greenhouse: [acme]\n")
    before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
    scout(home)
    after = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
    assert before == after


def test_nothing_to_scout(home, capsys):
    watch(home, "cargo: false\n")
    assert scout(home) == 0
    assert "No boards to check" in capsys.readouterr().out


@responses.activate
def test_untrusted_titles_are_flattened(home, capsys):
    serve("acme", gh_board("Engineer\n# Fake heading"))
    watch(home, "greenhouse: [acme]\n")
    assert scout(home) == 0
    assert "\n# Fake heading" not in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["filters.yml", "watchlist.yml"])
def test_scout_needs_the_config(home, capsys, missing):
    watch(home, "greenhouse: [acme]\n")
    (home / "config" / missing).unlink()
    assert scout(home) == 2
    assert missing in capsys.readouterr().err


@responses.activate
def test_scout_skips_the_other_workday_boards_after_a_rate_limit(home, capsys):
    responses.post(workday.LIST_URL.format(company="acme", server="wd5", site="Ext"), status=429)
    watch(home, "workday: [acme.wd5/Ext, beta.wd1/Jobs]\n")
    assert scout(home) == 0
    out = capsys.readouterr().out
    assert "workday:acme.wd5/Ext: couldn't check" in out
    assert "workday:beta.wd1/Jobs: skipped after a workday rate limit" in out
    assert not any("beta" in c.request.url for c in responses.calls)
