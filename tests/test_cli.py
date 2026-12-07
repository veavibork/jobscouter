import io
import json
import shutil
import sys
from pathlib import Path

import pytest
import responses
from fakes import FakeGitHub

from jobscouter.cli import main
from jobscouter.sources import ashby, lever
from jobscouter.sources.greenhouse import API_URL

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(*parts: str):
    return json.loads(FIXTURES.joinpath(*parts).read_text(encoding="utf-8"))


GH_SAMPLE = load_fixture("greenhouse", "jobs_sample.json")
LEVER_SAMPLE = load_fixture("lever", "postings_sample.json")
ASHBY_SAMPLE = load_fixture("ashby", "job_board_sample.json")

FILTERS = """\
salary: {require_listed: false, currency: USD, min_annual: 100000}
location: {remote_only: false, countries: []}
titles: {include_any: [], exclude_any: []}
description: {exclude_any: []}
digest: {max_items: 50}
"""


class RepoFakeGitHub(FakeGitHub):
    def __init__(self, private: bool = True, is_template: bool = False) -> None:
        super().__init__()
        self.repo_info = {"private": private, "is_template": is_template}

    def get_repo(self) -> dict:
        return self.repo_info


@pytest.fixture
def workdir(tmp_path, monkeypatch) -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "filters.yml").write_text(FILTERS, encoding="utf-8")
    (tmp_path / "config" / "watchlist.yml").write_text(
        "greenhouse: [board-a, board-b]\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run(args, gh=None, env=None, today="2026-12-07"):
    gh = gh if gh is not None else RepoFakeGitHub()
    code = main(["run", "--today", today, *args], env=env or {}, github_factory=lambda env: gh)
    return code, gh


def mock_board(slug, status=200, data=None):
    responses.get(
        API_URL.format(board=slug), json=data if data is not None else GH_SAMPLE, status=status
    )


@responses.activate
def test_full_run_publishes_and_saves_state(workdir):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    code, gh = run([])
    assert code == 0
    (issue,) = gh.issues.values()
    assert issue["title"].startswith("jobscouter: 5 new (2026-12-07)")
    seen = json.loads((workdir / "state" / "seen.json").read_text(encoding="utf-8"))
    assert len(seen) == 5
    assert (workdir / "results" / "latest.csv").is_file()


@responses.activate
def test_second_run_shows_nothing_new_and_records_ticks(workdir):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    _, gh = run([])
    (first,) = gh.issues
    marker = "applied <!-- jobscouter:applied:greenhouse:8771512002 -->"
    gh.issues[first]["body"] = gh.issues[first]["body"].replace(
        f"- [ ] {marker}", f"- [x] {marker}"
    )
    code, gh = run([], gh=gh, today="2026-12-08")
    assert code == 0
    assert len(gh.issues) == 1
    assert gh.issues[first]["state"] == "closed"
    decisions = json.loads((workdir / "state" / "decisions.json").read_text(encoding="utf-8"))
    assert decisions["greenhouse:8771512002"]["decision"] == "applied"


@responses.activate
def test_dry_run_touches_nothing(workdir, capsys):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    code = main(["run", "--dry-run", "--today", "2026-12-07"], env={}, github_factory=None)
    assert code == 0
    assert not (workdir / "state").exists()
    out = capsys.readouterr().out
    assert "jobscouter: 5 new (2026-12-07)" in out


@responses.activate
def test_dry_run_prints_any_character_on_a_cp1252_console(workdir, monkeypatch):
    data = json.loads(json.dumps(GH_SAMPLE))
    data["jobs"][0]["title"] = "Engineer ⁠ Rust"
    mock_board("board-a", data=data)
    mock_board("board-b", data={"jobs": []})
    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)
    code = main(["run", "--dry-run", "--today", "2026-12-07"], env={}, github_factory=None)
    sys.stdout.flush()
    assert code == 0
    assert "Engineer ⁠ Rust" in raw.getvalue().decode("utf-8")


@responses.activate
def test_one_failing_board_is_reported_but_run_succeeds(workdir, tmp_path):
    mock_board("board-a")
    mock_board("board-b", status=404, data={"status": 404})
    summary = tmp_path / "summary.md"
    code, gh = run([], env={"GITHUB_STEP_SUMMARY": str(summary)})
    assert code == 0
    assert len(gh.issues) == 1
    text = summary.read_text(encoding="utf-8")
    assert "board-b" in text
    assert "not found" in text


@responses.activate
def test_all_boards_failing_stops_before_touching_github(workdir):
    mock_board("board-a", status=500, data={})
    mock_board("board-b", status=500, data={})
    gh = RepoFakeGitHub()
    gh.add("old digest")
    code, gh = run([], gh=gh)
    assert code == 1
    assert gh.list_calls == []
    assert gh.issues[1]["state"] == "open"
    assert not (workdir / "state").exists()


def test_template_repo_does_nothing(workdir):
    code, gh = run([], gh=RepoFakeGitHub(is_template=True))
    assert code == 0
    assert gh.list_calls == []
    assert not (workdir / "state").exists()


def test_public_repo_is_refused(workdir, capsys):
    code, gh = run([], gh=RepoFakeGitHub(private=False))
    assert code == 2
    assert "public" in capsys.readouterr().err
    assert gh.list_calls == []


@responses.activate
def test_public_repo_allowed_with_explicit_opt_in(workdir):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    code, _ = run([], gh=RepoFakeGitHub(private=False), env={"JOBSCOUTER_ALLOW_PUBLIC": "true"})
    assert code == 0


@responses.activate
def test_unsupported_sources_are_warned_not_fatal(workdir, tmp_path):
    (workdir / "config" / "watchlist.yml").write_text(
        "greenhouse: [board-a]\nlever: [x]\nashby: [y]\ncargo: true\nworkday: [z]\n",
        encoding="utf-8",
    )
    mock_board("board-a")
    responses.get(lever.API_URL.format(board="x"), json=[])
    responses.get(ashby.API_URL.format(board="y"), json={"jobs": []})
    summary = tmp_path / "summary.md"
    code, _ = run([], env={"GITHUB_STEP_SUMMARY": str(summary)})
    assert code == 0
    text = summary.read_text(encoding="utf-8")
    for name in ("cargo", "workday"):
        assert f"{name}: arrives in KICKOFF" in text
    for name in ("lever", "ashby"):
        assert f"{name}: arrives" not in text


@responses.activate
def test_all_three_sources_are_fetched(workdir):
    (workdir / "config" / "watchlist.yml").write_text(
        "greenhouse: [board-a]\nlever: [lever-co]\nashby: [ashby-co]\n", encoding="utf-8"
    )
    mock_board("board-a")
    responses.get(lever.API_URL.format(board="lever-co"), json=LEVER_SAMPLE)
    responses.get(ashby.API_URL.format(board="ashby-co"), json=ASHBY_SAMPLE)
    code, _ = run([])
    assert code == 0
    seen = json.loads((workdir / "state" / "seen.json").read_text(encoding="utf-8"))
    assert {uid.split(":")[0] for uid in seen} == {"greenhouse", "lever", "ashby"}
    assert all(entry["posted"] for entry in seen.values())


@responses.activate
def test_lever_boards_are_fetched_with_greenhouse(workdir):
    (workdir / "config" / "watchlist.yml").write_text(
        "greenhouse: [board-a]\nlever: [lever-co]\n", encoding="utf-8"
    )
    mock_board("board-a")
    responses.get(lever.API_URL.format(board="lever-co"), json=LEVER_SAMPLE)
    code, _ = run([])
    assert code == 0
    seen = json.loads((workdir / "state" / "seen.json").read_text(encoding="utf-8"))
    assert {uid.split(":")[0] for uid in seen} == {"greenhouse", "lever"}


@responses.activate
def test_pay_is_read_from_description_when_not_structured(workdir, tmp_path):
    (workdir / "config" / "watchlist.yml").write_text("lever: [lever-co]\n", encoding="utf-8")
    responses.get(lever.API_URL.format(board="lever-co"), json=LEVER_SAMPLE)
    summary = tmp_path / "summary.md"
    code, _ = run([], env={"GITHUB_STEP_SUMMARY": str(summary)})
    assert code == 0
    csv_text = (workdir / "results" / "latest.csv").read_text(encoding="utf-8")
    row = next(line for line in csv_text.splitlines() if "3910baa9" in line)
    assert "$137,300–$166,000/yr (from description)" in row
    assert "Pay read from description: 2" in summary.read_text(encoding="utf-8")


@responses.activate
def test_last_seen_moves_only_when_the_board_still_lists_the_posting(workdir):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    run([], today="2026-12-07")
    responses.replace(responses.GET, API_URL.format(board="board-a"), status=503)
    run([], today="2026-12-08")
    seen = json.loads((workdir / "state" / "seen.json").read_text(encoding="utf-8"))
    assert {e["last_seen"] for e in seen.values()} == {"2026-12-07"}
    responses.replace(responses.GET, API_URL.format(board="board-a"), json=GH_SAMPLE)
    run([], today="2026-12-09")
    seen = json.loads((workdir / "state" / "seen.json").read_text(encoding="utf-8"))
    assert {e["last_seen"] for e in seen.values()} == {"2026-12-09"}
    assert {e["first_seen"] for e in seen.values()} == {"2026-12-07"}


@responses.activate
def test_lever_only_watchlist_is_accepted(workdir):
    (workdir / "config" / "watchlist.yml").write_text("lever: [lever-co]\n", encoding="utf-8")
    responses.get(lever.API_URL.format(board="lever-co"), json=[])
    code, _ = run([])
    assert code == 0


def test_empty_watchlist_is_an_error(workdir, capsys):
    (workdir / "config" / "watchlist.yml").write_text("greenhouse: []\n", encoding="utf-8")
    code, gh = run([])
    assert code == 2
    assert "watchlist" in capsys.readouterr().err


def test_bad_config_is_reported(workdir, capsys):
    (workdir / "config" / "filters.yml").write_text("salary: {min_anual: 1}\n", encoding="utf-8")
    code, _ = run([])
    assert code == 2
    assert "min_anual" in capsys.readouterr().err


def test_broken_state_stops_the_run(workdir, capsys):
    (workdir / "state").mkdir()
    (workdir / "state" / "seen.json").write_text("{oops", encoding="utf-8")
    code, gh = run([])
    assert code == 2
    assert "seen.json" in capsys.readouterr().err


@responses.activate
def test_example_template_config_runs(tmp_path, monkeypatch):
    repo_root = Path(__file__).resolve().parent.parent
    shutil.copytree(repo_root / "config", tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    mock_board("example-co", status=404, data={"status": 404})
    responses.get(lever.API_URL.format(board="example-co"), status=404, json={"ok": False})
    responses.get(ashby.API_URL.format(board="example-co"), status=404, body="Not Found")
    code, gh = run([])
    assert code == 1
    assert gh.issues == {}


@responses.activate
def test_posting_dated_in_the_future_is_still_published(workdir):
    future = json.loads(json.dumps(GH_SAMPLE))
    for job in future["jobs"]:
        job["first_published"] = "2026-12-08T03:00:00+00:00"
    mock_board("board-a", data=future)
    mock_board("board-b", data={"jobs": []})
    code, gh = run([], today="2026-12-07")
    assert code == 0
    (issue,) = gh.issues.values()
    assert issue["title"].startswith("jobscouter: 5 new")
