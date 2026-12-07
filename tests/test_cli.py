import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import responses

from jobscouter.cli import main
from jobscouter.sources import ashby, lever
from jobscouter.sources.greenhouse import API_URL

FIXTURES = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parent.parent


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


@pytest.fixture
def workdir(tmp_path, monkeypatch) -> Path:
    config = tmp_path / "local" / "config"
    config.mkdir(parents=True)
    (config / "filters.yml").write_text(FILTERS, encoding="utf-8")
    (config / "watchlist.yml").write_text("greenhouse: [board-a, board-b]\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run(*args, today="2026-12-07"):
    return main(["run", "--today", today, *args])


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def watch(workdir: Path, text: str) -> None:
    (workdir / "local" / "config" / "watchlist.yml").write_text(text, encoding="utf-8")


def mock_board(slug, status=200, data=None):
    responses.get(
        API_URL.format(board=slug), json=data if data is not None else GH_SAMPLE, status=status
    )


def renumbered(data: dict, offset: int) -> dict:
    copy = json.loads(json.dumps(data))
    for job in copy["jobs"]:
        job["id"] += offset
    return copy


@responses.activate
def test_full_run_writes_local_files_only(workdir, capsys):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    digest = workdir / "local" / "digests" / "2026-12-07.md"
    assert digest.read_text(encoding="utf-8").startswith("# jobscouter: 5 new (2026-12-07)")
    assert len(read_json(workdir / "local" / "state" / "seen.json")) == 5
    assert (workdir / "local" / "results" / "latest.csv").is_file()
    out = capsys.readouterr().out
    assert "- New matches: 5" in out
    assert str(Path("local") / "digests" / "2026-12-07.md") in out


@responses.activate
def test_second_run_with_nothing_new_writes_no_digest(workdir, capsys):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    run(today="2026-12-07")
    assert run(today="2026-12-08") == 0
    assert not (workdir / "local" / "digests" / "2026-12-08.md").exists()
    assert "- New matches: 0" in capsys.readouterr().out


@responses.activate
def test_second_run_on_the_same_day_keeps_the_first_digest(workdir):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    run()
    responses.replace(responses.GET, API_URL.format(board="board-b"), json=renumbered(GH_SAMPLE, 7))
    run()
    digests = workdir / "local" / "digests"
    assert sorted(p.name for p in digests.iterdir()) == ["2026-12-07-2.md", "2026-12-07.md"]


@responses.activate
def test_dry_run_touches_nothing(workdir, capsys):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run("--dry-run") == 0
    assert sorted(p.name for p in (workdir / "local").iterdir()) == ["config"]
    assert "# jobscouter: 5 new (2026-12-07)" in capsys.readouterr().out


@responses.activate
def test_dry_run_prints_any_character_on_a_cp1252_console(workdir, monkeypatch):
    data = json.loads(json.dumps(GH_SAMPLE))
    data["jobs"][0]["title"] = "Engineer ⁠ Rust"
    mock_board("board-a", data=data)
    mock_board("board-b", data={"jobs": []})
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    code = run("--dry-run")
    sys.stdout.flush()
    assert code == 0
    assert "Engineer ⁠ Rust" in raw.getvalue().decode("utf-8")


@responses.activate
def test_one_failing_board_is_reported_but_run_succeeds(workdir, capsys):
    mock_board("board-a")
    mock_board("board-b", status=404, data={"status": 404})
    assert run() == 0
    out = capsys.readouterr().out
    assert "board-b" in out
    assert "not found" in out


@responses.activate
def test_all_boards_failing_changes_nothing(workdir):
    mock_board("board-a", status=500, data={})
    mock_board("board-b", status=500, data={})
    assert run() == 1
    assert sorted(p.name for p in (workdir / "local").iterdir()) == ["config"]


@responses.activate
def test_unsupported_sources_are_warned_not_fatal(workdir, capsys):
    watch(workdir, "greenhouse: [board-a]\nlever: [x]\nashby: [y]\ncargo: true\nworkday: [z]\n")
    mock_board("board-a")
    responses.get(lever.API_URL.format(board="x"), json=[])
    responses.get(ashby.API_URL.format(board="y"), json={"jobs": []})
    assert run() == 0
    out = capsys.readouterr().out
    for name in ("cargo", "workday"):
        assert f"{name}: arrives in KICKOFF" in out
    for name in ("lever", "ashby"):
        assert f"{name}: arrives" not in out


@responses.activate
def test_all_three_sources_are_fetched(workdir):
    watch(workdir, "greenhouse: [board-a]\nlever: [lever-co]\nashby: [ashby-co]\n")
    mock_board("board-a")
    responses.get(lever.API_URL.format(board="lever-co"), json=LEVER_SAMPLE)
    responses.get(ashby.API_URL.format(board="ashby-co"), json=ASHBY_SAMPLE)
    assert run() == 0
    seen = read_json(workdir / "local" / "state" / "seen.json")
    assert {uid.split(":")[0] for uid in seen} == {"greenhouse", "lever", "ashby"}
    assert all(entry["posted"] for entry in seen.values())


@responses.activate
def test_pay_is_read_from_description_when_not_structured(workdir, capsys):
    watch(workdir, "lever: [lever-co]\n")
    responses.get(lever.API_URL.format(board="lever-co"), json=LEVER_SAMPLE)
    assert run() == 0
    csv_text = (workdir / "local" / "results" / "latest.csv").read_text(encoding="utf-8")
    row = next(line for line in csv_text.splitlines() if "3910baa9" in line)
    assert "$137,300–$166,000/yr (from description)" in row
    assert "Pay read from description: 2" in capsys.readouterr().out


@responses.activate
def test_last_seen_moves_only_when_the_board_still_lists_the_posting(workdir):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    run(today="2026-12-07")
    responses.replace(responses.GET, API_URL.format(board="board-a"), status=503)
    run(today="2026-12-08")
    seen = read_json(workdir / "local" / "state" / "seen.json")
    assert {e["last_seen"] for e in seen.values()} == {"2026-12-07"}
    responses.replace(responses.GET, API_URL.format(board="board-a"), json=GH_SAMPLE)
    run(today="2026-12-09")
    seen = read_json(workdir / "local" / "state" / "seen.json")
    assert {e["last_seen"] for e in seen.values()} == {"2026-12-09"}
    assert {e["first_seen"] for e in seen.values()} == {"2026-12-07"}


@responses.activate
def test_posting_dated_in_the_future_is_still_shown(workdir):
    future = json.loads(json.dumps(GH_SAMPLE))
    for job in future["jobs"]:
        job["first_published"] = "2026-12-08T03:00:00+00:00"
    mock_board("board-a", data=future)
    mock_board("board-b", data={"jobs": []})
    assert run(today="2026-12-07") == 0
    digest = workdir / "local" / "digests" / "2026-12-07.md"
    assert digest.read_text(encoding="utf-8").startswith("# jobscouter: 5 new")


@responses.activate
def test_lever_only_watchlist_is_accepted(workdir):
    watch(workdir, "lever: [lever-co]\n")
    responses.get(lever.API_URL.format(board="lever-co"), json=[])
    assert run() == 0


def test_empty_watchlist_is_an_error(workdir, capsys):
    watch(workdir, "greenhouse: []\n")
    assert run() == 2
    assert "watchlist" in capsys.readouterr().err


def test_bad_config_is_reported(workdir, capsys):
    (workdir / "local" / "config" / "filters.yml").write_text(
        "salary: {min_anual: 1}\n", encoding="utf-8"
    )
    assert run() == 2
    assert "min_anual" in capsys.readouterr().err


def test_missing_personal_config_points_to_init(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert run() == 2
    assert "python -m jobscouter init" in capsys.readouterr().err


def test_broken_state_stops_the_run(workdir, capsys):
    (workdir / "local" / "state").mkdir()
    (workdir / "local" / "state" / "seen.json").write_text("{oops", encoding="utf-8")
    assert run() == 2
    assert "seen.json" in capsys.readouterr().err


# init


@pytest.fixture
def template(tmp_path, monkeypatch) -> Path:
    shutil.copytree(REPO_ROOT / "config", tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_init_copies_the_example_config(template, capsys):
    assert main(["init"]) == 0
    for name in ("filters.yml", "watchlist.yml"):
        copied = template / "local" / "config" / name
        assert copied.read_bytes() == (template / "config" / name).read_bytes()
    assert "local" in capsys.readouterr().out


def test_init_never_overwrites_personal_config(template, capsys):
    personal = template / "local" / "config" / "watchlist.yml"
    personal.parent.mkdir(parents=True)
    personal.write_text("greenhouse: [mine]\n", encoding="utf-8")
    assert main(["init"]) == 0
    assert personal.read_text(encoding="utf-8") == "greenhouse: [mine]\n"
    assert (template / "local" / "config" / "filters.yml").is_file()
    assert "kept your existing" in capsys.readouterr().out


def test_init_without_examples_is_an_error(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 2
    assert "example config" in capsys.readouterr().err


@responses.activate
def test_example_config_runs_after_init(template):
    main(["init"])
    mock_board("example-co", status=404, data={"status": 404})
    responses.get(lever.API_URL.format(board="example-co"), status=404, json={"ok": False})
    responses.get(ashby.API_URL.format(board="example-co"), status=404, body="Not Found")
    assert run() == 1


# Personal data never gets committed


def test_personal_folder_is_ignored_by_git():
    git = shutil.which("git")
    if git is None or not (REPO_ROOT / ".git").exists():
        pytest.skip("needs git and a git checkout")
    for path in ("local/config/watchlist.yml", "local/state/seen.json", "local/digests/x.md"):
        result = subprocess.run(  # noqa: S603
            [git, "check-ignore", "-q", path], cwd=REPO_ROOT, check=False
        )
        assert result.returncode == 0, f"{path} is not ignored by git"
