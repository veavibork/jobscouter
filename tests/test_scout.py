import copy
import json
from pathlib import Path

import pytest
import responses

from jobscouter.boards import COLUMNS
from jobscouter.cli import main
from jobscouter.sources import greenhouse, lever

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
HEADER = ",".join(COLUMNS)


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
    (config / "watchlist.yml").write_text("greenhouse: [watched]\n", encoding="utf-8")
    return tmp_path


def boards_file(home, *lines):
    (home / "boards.csv").write_text("\n".join([HEADER, *lines]) + "\n", encoding="utf-8")


def scout(home, *args):
    return main(["scout", "--home", str(home), *args])


@responses.activate
def test_scout_reports_jobs_and_matches_per_board(home, capsys):
    serve("acme", gh_board("Backend Engineer", "Data Engineer", "Engineering Intern", "Designer"))
    boards_file(home, "greenhouse,acme,Acme Corp,new,,link,2026-12-08")
    assert scout(home) == 0
    out = capsys.readouterr().out
    assert "greenhouse:acme (Acme Corp): 4 jobs, 2 match" in out
    assert "Backend Engineer" in out
    assert "Data Engineer" in out
    assert "Designer" not in out
    assert "greenhouse: [acme]" in out


@responses.activate
def test_scout_shows_why_postings_were_dropped(home, capsys):
    serve("acme", gh_board("Engineering Intern", "Designer"))
    boards_file(home, "greenhouse,acme,Acme,new,,link,2026-12-08")
    assert scout(home) == 0
    out = capsys.readouterr().out
    assert "2 jobs, 0 match" in out
    assert "dropped: title 2" in out
    assert "Lines for watchlist.yml" not in out


@responses.activate
def test_scout_checks_new_boards_unless_asked_for_quiet_ones(home, capsys):
    serve("fresh", gh_board("Engineer"))
    serve("sleepy", gh_board("Engineer"))
    boards_file(
        home,
        "greenhouse,fresh,Fresh,new,,link,d",
        "greenhouse,sleepy,Sleepy,quiet,,tested,d",
        "greenhouse,nope,Nope,ruled out,agency,tested,d",
    )
    assert scout(home) == 0
    first = capsys.readouterr().out
    assert "fresh" in first and "sleepy" not in first
    assert scout(home, "--quiet") == 0
    second = capsys.readouterr().out
    assert "fresh" in second and "sleepy" in second
    assert "nope" not in second
    called = {c.request.url.split("/boards/")[1].split("/")[0] for c in responses.calls}
    assert "nope" not in called


@responses.activate
def test_boards_with_more_matches_come_first(home, capsys):
    serve("one", gh_board("Engineer", "Designer"))
    serve("two", gh_board("Engineer", "Data Engineer"))
    boards_file(home, "greenhouse,one,One,new,,link,d", "greenhouse,two,Two,new,,link,d")
    assert scout(home) == 0
    out = capsys.readouterr().out
    assert out.index("greenhouse:two") < out.index("greenhouse:one")


@responses.activate
def test_gone_and_failed_boards_are_reported(home, capsys):
    serve("gone", {"status": 404, "error": "Job not found"}, status=404)
    responses.get(lever.API_URL.format(board="down"), status=500)
    boards_file(home, "greenhouse,gone,Gone,new,,link,d", "lever,down,Down,new,,link,d")
    assert scout(home) == 0
    out = capsys.readouterr().out
    assert "greenhouse:gone: no longer exists" in out
    assert "lever:down: couldn't check" in out


def test_watched_boards_are_skipped(home, capsys):
    boards_file(home, "greenhouse,Watched,Watched,new,,link,d")
    assert scout(home) == 0
    assert "greenhouse:Watched: already watched" in capsys.readouterr().out


def test_scout_changes_no_files(home, capsys):
    boards_file(home, "greenhouse,watched,W,new,,link,d")
    before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
    scout(home)
    after = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
    assert before == after


def test_nothing_to_scout(home, capsys):
    assert scout(home) == 0
    assert "No boards to check" in capsys.readouterr().out


@responses.activate
def test_untrusted_titles_are_flattened(home, capsys):
    serve("acme", gh_board("Engineer\n# Fake heading"))
    boards_file(home, "greenhouse,acme,Acme,new,,link,d")
    assert scout(home) == 0
    assert "\n# Fake heading" not in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["filters.yml", "watchlist.yml"])
def test_scout_needs_the_config(home, capsys, missing):
    (home / "config" / missing).unlink()
    assert scout(home) == 2
    assert missing in capsys.readouterr().err
