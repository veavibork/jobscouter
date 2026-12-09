import csv
import io
import json
import re
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
import responses

from jobscouter import aipass, cli, viewer
from jobscouter.cli import main
from jobscouter.decisions import Decisions, DecisionsError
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


def decisions(workdir: Path) -> list[dict]:
    path = workdir / "local" / "decisions.csv"
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))


def set_action(workdir: Path, uid: str, action: str) -> None:
    path = workdir / "local" / "decisions.csv"
    rows = decisions(workdir)
    for row in rows:
        if row["uid"] == uid:
            row["action"] = action
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def stored(workdir: Path) -> dict[str, dict]:
    path = workdir / "local" / "state" / "postings.db"
    query = "SELECT uid, data, first_seen, last_seen, gone_since FROM postings"
    with closing(sqlite3.connect(path)) as conn:
        return {
            uid: {"data": json.loads(data), "first_seen": f, "last_seen": la, "gone_since": g}
            for uid, data, f, la, g in conn.execute(query)
        }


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
    assert [r["action"] for r in decisions(workdir)] == ["open"] * 5
    assert len(stored(workdir)) == 7
    assert sorted(p.name for p in (workdir / "local").iterdir()) == [
        "config",
        "decisions.csv",
        "state",
    ]
    out = capsys.readouterr().out
    assert "- New matches: 5" in out
    assert "digest" not in out.lower()


@responses.activate
def test_progress_counts_boards_on_stderr(workdir, capsys):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run("--progress") == 0
    captured = capsys.readouterr()
    progress = [line for line in captured.err.splitlines() if line.startswith("progress: ")]
    assert progress == ["progress: board 1 of 2", "progress: board 2 of 2"]
    assert "progress" not in captured.out


@responses.activate
def test_no_progress_unless_asked(workdir, capsys):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    assert "progress" not in capsys.readouterr().err


@responses.activate
def test_old_digest_config_is_noted_not_fatal(workdir, capsys):
    filters = workdir / "local" / "config" / "filters.yml"
    filters.write_text(FILTERS + "digest: {max_items: 50}\n", encoding="utf-8")
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    assert "the digest section is no longer used" in capsys.readouterr().out


@responses.activate
def test_second_run_with_nothing_new_adds_no_rows(workdir, capsys):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    run(today="2026-12-07")
    before = (workdir / "local" / "decisions.csv").read_bytes()
    assert run(today="2026-12-08") == 0
    assert (workdir / "local" / "decisions.csv").read_bytes() == before
    assert "- New matches: 0" in capsys.readouterr().out


@responses.activate
def test_dry_run_touches_nothing(workdir, capsys):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run("--dry-run") == 0
    assert sorted(p.name for p in (workdir / "local").iterdir()) == ["config"]
    out = capsys.readouterr().out
    assert "### New matches (dry run; nothing saved)" in out
    assert out.count("https://") == 5


@responses.activate
def test_dry_run_lines_are_plain_text(workdir, capsys):
    data = json.loads(json.dumps(GH_SAMPLE))
    data["jobs"][0]["title"] = "Engineer\x1b[2J\nRust"
    mock_board("board-a", data=data)
    mock_board("board-b", data={"jobs": []})
    assert run("--dry-run") == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "Engineer[2J Rust" in out


@responses.activate
def test_dry_run_prints_any_character_on_a_cp1252_console(workdir, monkeypatch):
    data = json.loads(json.dumps(GH_SAMPLE))
    data["jobs"][0]["title"] = "Engineer ✓ Rust"
    mock_board("board-a", data=data)
    mock_board("board-b", data={"jobs": []})
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    code = run("--dry-run")
    sys.stdout.flush()
    assert code == 0
    assert "Engineer ✓ Rust" in raw.getvalue().decode("utf-8")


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
def test_all_three_sources_are_fetched(workdir):
    watch(workdir, "greenhouse: [board-a]\nlever: [lever-co]\nashby: [ashby-co]\n")
    mock_board("board-a")
    responses.get(lever.API_URL.format(board="lever-co"), json=LEVER_SAMPLE)
    responses.get(ashby.API_URL.format(board="ashby-co"), json=ASHBY_SAMPLE)
    assert run() == 0
    rows = stored(workdir)
    assert {uid.split(":")[0] for uid in rows} == {"greenhouse", "lever", "ashby"}
    assert all(row["data"]["posted"] for row in rows.values())


@responses.activate
def test_pay_is_read_from_description_when_not_structured(workdir, capsys):
    watch(workdir, "lever: [lever-co]\n")
    responses.get(lever.API_URL.format(board="lever-co"), json=LEVER_SAMPLE)
    assert run("--dry-run") == 0
    out = capsys.readouterr().out
    row = next(line for line in out.splitlines() if "3910baa9" in line)
    assert "$137,300–$166,000/yr (from description)" in row
    assert "Pay read from description: 2" in out


@responses.activate
def test_last_seen_moves_only_when_the_board_still_lists_the_posting(workdir):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    run(today="2026-12-07")
    responses.replace(responses.GET, API_URL.format(board="board-a"), status=503)
    run(today="2026-12-08")
    rows = stored(workdir).values()
    assert {(e["last_seen"], e["gone_since"]) for e in rows} == {("2026-12-07", None)}
    responses.replace(responses.GET, API_URL.format(board="board-a"), json=GH_SAMPLE)
    run(today="2026-12-09")
    rows = stored(workdir).values()
    assert {e["last_seen"] for e in rows} == {"2026-12-09"}
    assert {e["first_seen"] for e in rows} == {"2026-12-07"}


@responses.activate
def test_filter_change_applies_to_stored_postings(workdir):
    filters = workdir / "local" / "config" / "filters.yml"
    filters.write_text(FILTERS.replace("include_any: []", "include_any: [zzzz]"), "utf-8")
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    run(today="2026-12-07")
    assert not (workdir / "local" / "decisions.csv").exists()
    filters.write_text(FILTERS, encoding="utf-8")
    responses.replace(responses.GET, API_URL.format(board="board-a"), status=503)
    assert run(today="2026-12-08") == 0
    assert len(decisions(workdir)) == 5


@responses.activate
def test_users_actions_are_never_changed(workdir):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    run(today="2026-12-07")
    first = decisions(workdir)[0]["uid"]
    set_action(workdir, first, "skipped")
    before = (workdir / "local" / "decisions.csv").read_bytes()
    responses.replace(responses.GET, API_URL.format(board="board-b"), json=renumbered(GH_SAMPLE, 7))
    run(today="2026-12-08")
    after = (workdir / "local" / "decisions.csv").read_bytes()
    assert after.startswith(before)
    assert len(decisions(workdir)) == 10


@responses.activate
def test_watched_posting_that_leaves_its_board_is_in_the_summary(workdir, capsys):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    run(today="2026-12-07")
    uid = decisions(workdir)[0]["uid"]
    set_action(workdir, uid, "will apply")
    fewer = json.loads(json.dumps(GH_SAMPLE))
    fewer["jobs"] = [j for j in fewer["jobs"] if f"greenhouse:{j['id']}" != uid]
    responses.replace(responses.GET, API_URL.format(board="board-a"), json=fewer)
    capsys.readouterr()
    assert run(today="2026-12-08") == 0
    out = capsys.readouterr().out
    assert "- Gone from boards (yours to check): 1" in out
    gone = out.split("### Gone from boards (yours to check)")[1]
    assert "your action: will apply" in gone
    assert uid in gone
    assert [r["action"] for r in decisions(workdir) if r["uid"] == uid] == ["will apply"]


@responses.activate
def test_bad_decision_row_is_warned_and_the_run_completes(workdir, capsys):
    path = workdir / "local" / "decisions.csv"
    path.write_text("uid,action\ngreenhouse:8374941,skiped\n", encoding="utf-8")
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    out = capsys.readouterr().out
    assert "line 2" in out
    assert "skiped" in out
    assert [r["uid"] for r in decisions(workdir)].count("greenhouse:8374941") == 1


@responses.activate
def test_locked_decisions_file_fails_but_keeps_the_postings(workdir, monkeypatch, capsys):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})

    def locked(*_args):
        raise DecisionsError("decisions.csv: could not save new rows")

    monkeypatch.setattr(Decisions, "_write", locked)
    assert run(today="2026-12-07") == 1
    assert "decisions.csv" in capsys.readouterr().err
    assert len(stored(workdir)) == 7
    monkeypatch.undo()
    monkeypatch.chdir(workdir)
    run(today="2026-12-08")
    assert len(decisions(workdir)) == 5


@responses.activate
def test_posting_dated_in_the_future_is_still_shown(workdir):
    future = json.loads(json.dumps(GH_SAMPLE))
    for job in future["jobs"]:
        job["first_published"] = "2026-12-08T03:00:00+00:00"
    mock_board("board-a", data=future)
    mock_board("board-b", data={"jobs": []})
    assert run(today="2026-12-07") == 0
    assert len(decisions(workdir)) == 5


@responses.activate
def test_lever_only_watchlist_is_accepted(workdir):
    watch(workdir, "lever: [lever-co]\n")
    responses.get(lever.API_URL.format(board="lever-co"), json=[])
    assert run() == 0


AI_ON = FILTERS + "ai_pass: {enabled: true, model: haiku, question: 'Is this hands-on?'}\n"


@pytest.fixture
def fake_claude(monkeypatch):
    calls = []

    def run(cmd, prompt, cwd):
        calls.append(prompt)
        ids = re.findall(r'<posting id="(p\d+)">', prompt)
        answers = [
            {"id": i, "gaps": ["AWS required"], "label": "maybe", "reason": "Not sure."}
            for i in ids
        ]
        result = {"type": "result", "is_error": False, "structured_output": {"answers": answers}}
        return 0, json.dumps(result)

    monkeypatch.setattr(aipass, "find_claude", lambda: "claude.exe")
    monkeypatch.setattr(aipass, "_run_claude", run)
    return calls


def ai_on(workdir: Path) -> None:
    (workdir / "local" / "config" / "filters.yml").write_text(AI_ON, encoding="utf-8")


@responses.activate
def test_ai_pass_labels_new_matches(workdir, fake_claude, capsys):
    ai_on(workdir)
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    assert len(fake_claude) == 1
    assert {(r["ai_label"], r["ai_reason"]) for r in decisions(workdir)} == {("maybe", "Not sure.")}
    assert {r["ai_gaps"] for r in decisions(workdir)} == {"AWS required"}
    assert "- AI pass: 5 labeled (maybe 5)" in capsys.readouterr().out


def drop_column(path: Path, name: str) -> None:
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    columns = [c for c in rows[0] if c != name] if rows else []
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


OLD_HEADER = "uid,action,title,company,url,shown,updated,ai_label,ai_reason,notes"


@responses.activate
def test_ai_pass_adds_a_missing_gaps_column(workdir, fake_claude, capsys):
    ai_on(workdir)
    path = workdir / "local" / "decisions.csv"
    path.write_text(OLD_HEADER + "\n", encoding="utf-8")
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    assert path.read_text(encoding="utf-8").splitlines()[0] == OLD_HEADER + ",ai_gaps"
    assert {r["ai_gaps"] for r in decisions(workdir)} == {"AWS required"}
    assert "decisions.csv: added an 'ai_gaps' column" in capsys.readouterr().out


@responses.activate
def test_a_run_without_the_ai_pass_adds_no_gaps_column(workdir):
    path = workdir / "local" / "decisions.csv"
    path.write_text(OLD_HEADER + "\n", encoding="utf-8")
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    assert "ai_gaps" not in path.read_text(encoding="utf-8").splitlines()[0]


@responses.activate
def test_ai_pass_on_a_run_reports_the_profile(workdir, fake_claude, capsys):
    ai_on(workdir)
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    assert "- Profile: none; add profile.md to your personal folder" in capsys.readouterr().out


@responses.activate
def test_ai_pass_is_off_by_default(workdir, fake_claude):
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    assert fake_claude == []


@responses.activate
def test_dry_run_skips_the_ai_pass(workdir, fake_claude):
    ai_on(workdir)
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run("--dry-run") == 0
    assert fake_claude == []


@responses.activate
def test_ai_pass_failure_still_shows_every_match(workdir, monkeypatch, capsys):
    ai_on(workdir)
    monkeypatch.setattr(aipass, "find_claude", lambda: None)
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    assert [r["ai_label"] for r in decisions(workdir)] == [""] * 5
    out = capsys.readouterr().out
    assert "Claude Code" in out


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


def test_broken_postings_store_stops_the_run(workdir, capsys):
    (workdir / "local" / "state").mkdir()
    (workdir / "local" / "state" / "postings.db").write_text("oops " * 100, encoding="utf-8")
    assert run() == 2
    assert "postings.db" in capsys.readouterr().err


def test_unreadable_decisions_file_stops_the_run(workdir, capsys):
    (workdir / "local" / "decisions.csv").write_text("title,notes\n", encoding="utf-8")
    assert run() == 2
    assert "decisions.csv" in capsys.readouterr().err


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
    mock_board("gitlab", data={"jobs": []})
    responses.get(lever.API_URL.format(board="spotify"), json=[])
    responses.get(ashby.API_URL.format(board="openai"), json={"jobs": []})
    assert run() == 0


@responses.activate
def test_run_skips_smartrecruiters_boards_unless_turned_on(workdir, capsys):
    (workdir / "local" / "config" / "watchlist.yml").write_text(
        "greenhouse: [board-a]\nsmartrecruiters: [Acme, Beta]\n", encoding="utf-8"
    )
    mock_board("board-a", data={"jobs": []})
    assert run() == 0
    out = capsys.readouterr().out
    assert [c.request.url for c in responses.calls if "smartrecruiters" in c.request.url] == []
    assert "2 SmartRecruiters boards skipped" in out
    assert "use_smartrecruiters: true" in out


def test_run_with_only_turned_off_boards_says_how_to_turn_them_on(workdir, capsys):
    (workdir / "local" / "config" / "watchlist.yml").write_text(
        "smartrecruiters: [Acme]\n", encoding="utf-8"
    )
    assert run() == 2
    assert "use_smartrecruiters: true" in capsys.readouterr().err


CHALLENGE = json.loads((FIXTURES / "cloudflare_challenge.json").read_text(encoding="utf-8"))


@responses.activate
def test_run_stops_a_source_at_its_first_bot_check(workdir, capsys, waits):
    (workdir / "local" / "config" / "watchlist.yml").write_text(
        "greenhouse: [board-a, board-b, board-c]\nlever: [ok]\n", encoding="utf-8"
    )
    responses.get(
        API_URL.format(board="board-a"),
        status=CHALLENGE["status"],
        headers=CHALLENGE["headers"],
        body="<html>",
    )
    responses.get(lever.API_URL.format(board="ok"), json=[])
    assert run() == 0
    out = capsys.readouterr().out
    assert len([c for c in responses.calls if "greenhouse" in c.request.url]) == 1
    assert waits == []
    assert "blocked by a bot check" in out
    assert "- greenhouse: 2 boards skipped after a bot check (ADR 0002)" in out


# view


@pytest.fixture
def no_serving(monkeypatch):
    opened = []

    def stop(self):
        raise KeyboardInterrupt

    monkeypatch.setattr(viewer.ViewerServer, "serve_forever", stop)
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    return opened


def test_view_opens_the_browser_without_printing_the_key(workdir, no_serving, capsys):
    assert main(["view"]) == 0
    assert len(no_serving) == 1
    url = no_serving[0]
    assert url.startswith("http://127.0.0.1:")
    key = url.rstrip("/").rsplit("/", 1)[1]
    assert len(key) >= 40
    out = capsys.readouterr()
    assert key not in out.out + out.err
    assert "Ctrl+C" in out.out


def test_view_without_browser_prints_the_address(workdir, no_serving, capsys):
    assert main(["view", "--no-browser"]) == 0
    assert no_serving == []
    assert "http://127.0.0.1:" in capsys.readouterr().out


def test_view_address_is_written_out_before_serving(workdir, monkeypatch):
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="utf-8"))
    seen_before_serving = []

    def stop(self):
        seen_before_serving.append(raw.getvalue().decode("utf-8"))
        raise KeyboardInterrupt

    monkeypatch.setattr(viewer.ViewerServer, "serve_forever", stop)
    assert main(["view", "--no-browser"]) == 0
    assert "http://127.0.0.1:" in seen_before_serving[0]
    assert "Ctrl+C" in seen_before_serving[0]


def test_view_without_a_personal_folder_points_to_init(tmp_path, monkeypatch, no_serving, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["view"]) == 2
    assert "python -m jobscouter init" in capsys.readouterr().err
    assert no_serving == []


# Personal data never gets committed


def test_personal_folder_is_ignored_by_git():
    git = shutil.which("git")
    if git is None or not (REPO_ROOT / ".git").exists():
        pytest.skip("needs git and a git checkout")
    paths = (
        "local/config/watchlist.yml",
        "local/state/postings.db",
        "local/decisions.csv",
    )
    for path in paths:
        result = subprocess.run(  # noqa: S603
            [git, "check-ignore", "-q", path], cwd=REPO_ROOT, check=False
        )
        assert result.returncode == 0, f"{path} is not ignored by git"


# The review command


@pytest.fixture
def reviewable(workdir) -> list[str]:
    with responses.RequestsMock() as mock:
        for slug, data in (("board-a", GH_SAMPLE), ("board-b", {"jobs": []})):
            mock.get(API_URL.format(board=slug), json=data)
        assert run() == 0
    uids = [r["uid"] for r in decisions(workdir)]
    set_action(workdir, uids[0], "review me")
    set_action(workdir, uids[2], "review me")
    return uids


def review(*args):
    return main(["review", *args])


def test_review_labels_only_rows_marked_review_me(workdir, reviewable, fake_claude, capsys):
    assert review() == 0
    assert len(fake_claude) == 1
    assert fake_claude[0].count("<posting id=") == 2
    rows = {r["uid"]: r for r in decisions(workdir)}
    for uid in reviewable:
        marked = uid in (reviewable[0], reviewable[2])
        assert rows[uid]["action"] == ("reviewed" if marked else "open")
        assert rows[uid]["ai_label"] == ("maybe" if marked else "")
        assert rows[uid]["ai_gaps"] == ("AWS required" if marked else "")
    out = capsys.readouterr().out
    assert "- Marked 'review me': 2" in out
    assert "- Reviewed: 2 (maybe 2)" in out


def test_review_adds_a_missing_gaps_column(workdir, reviewable, fake_claude, capsys):
    path = workdir / "local" / "decisions.csv"
    drop_column(path, "ai_gaps")
    before = path.read_text(encoding="utf-8").splitlines()
    assert review() == 0
    after = path.read_text(encoding="utf-8").splitlines()
    assert after[0] == before[0] + ",ai_gaps"
    assert after[2] == before[2]
    rows = {r["uid"]: r for r in decisions(workdir)}
    assert rows[reviewable[0]]["ai_gaps"] == "AWS required"
    assert "decisions.csv: added an 'ai_gaps' column" in capsys.readouterr().out


def test_review_records_the_date_of_the_change(workdir, reviewable, fake_claude):
    assert review() == 0
    rows = {r["uid"]: r for r in decisions(workdir)}
    assert rows[reviewable[0]]["updated"] == date.today().isoformat()
    assert rows[reviewable[1]]["updated"] == ""


def test_review_sends_the_users_notes(workdir, reviewable, fake_claude):
    Decisions.load(workdir / "local" / "decisions.csv").update(
        {reviewable[2]: {"notes": "Is the travel a problem?"}, reviewable[1]: {"notes": "unmarked"}}
    )
    assert review() == 0
    prompt = fake_claude[0]
    assert prompt.count("<note ") == 1
    assert "Is the travel a problem?" in prompt
    assert "unmarked" not in prompt
    rows = {r["uid"]: r for r in decisions(workdir)}
    assert rows[reviewable[2]]["notes"] == "Is the travel a problem?"


@responses.activate
def test_run_adds_the_updated_column_to_an_older_file_and_says_so(workdir, capsys):
    path = workdir / "local" / "decisions.csv"
    path.write_text("uid,action,title,company,url,shown,notes\nlever:old,skipped,,,,,\n", "utf-8")
    mock_board("board-a")
    mock_board("board-b", data={"jobs": []})
    assert run() == 0
    rows = decisions(workdir)
    assert ",".join(rows[0]) == "uid,action,title,company,url,shown,notes,updated"
    assert rows[0]["action"] == "skipped"
    assert len(rows) == 6
    assert "decisions.csv: added an 'updated' column" in capsys.readouterr().out
    run()
    assert "added an 'updated' column" not in capsys.readouterr().out


def test_review_sends_the_profile_and_reports_it(workdir, reviewable, monkeypatch, capsys):
    (workdir / "local" / "profile.md").write_text("Wants internal Salesforce roles.", "utf-8")
    commands = []

    def run(cmd, prompt, cwd):
        commands.append(cmd)
        result = {"type": "result", "is_error": False, "structured_output": {"answers": []}}
        return 0, json.dumps(result)

    monkeypatch.setattr(aipass, "find_claude", lambda: "claude.exe")
    monkeypatch.setattr(aipass, "_run_claude", run)
    review()
    system = commands[0][commands[0].index("--system-prompt") + 1]
    assert "Wants internal Salesforce roles." in system
    assert "- Profile: profile.md (32 characters)" in capsys.readouterr().out


def test_review_without_a_profile_says_so(workdir, reviewable, fake_claude, capsys):
    assert review() == 0
    assert "- Profile: none; add profile.md to your personal folder" in capsys.readouterr().out


def test_review_with_nothing_marked_calls_no_one(workdir, fake_claude, capsys):
    assert review() == 0
    assert fake_claude == []
    assert "- Marked 'review me': 0" in capsys.readouterr().out


def test_review_failure_leaves_rows_marked(workdir, reviewable, monkeypatch, capsys):
    monkeypatch.setattr(aipass, "find_claude", lambda: None)
    assert review() == 1
    actions = [r["action"] for r in decisions(workdir)]
    assert actions.count("review me") == 2
    assert "Claude Code not found" in capsys.readouterr().out


def test_review_keeps_a_change_made_while_claude_was_working(
    workdir, reviewable, monkeypatch, capsys
):
    def run(cmd, prompt, cwd):
        set_action(workdir, reviewable[0], "skipped")
        ids = re.findall(r'<posting id="(p\d+)">', prompt)
        answers = [{"id": i, "gaps": [], "label": "good fit", "reason": "Yes."} for i in ids]
        result = {"type": "result", "is_error": False, "structured_output": {"answers": answers}}
        return 0, json.dumps(result)

    monkeypatch.setattr(aipass, "find_claude", lambda: "claude.exe")
    monkeypatch.setattr(aipass, "_run_claude", run)
    assert review() == 0
    rows = {r["uid"]: r for r in decisions(workdir)}
    first, third = rows[reviewable[0]], rows[reviewable[2]]
    assert (first["action"], first["ai_label"]) == ("skipped", "")
    assert (third["action"], third["ai_label"]) == ("reviewed", "good fit")
    out = capsys.readouterr().out
    assert f"{reviewable[0]} changed to 'skipped' during the review; label not saved" in out


def test_review_needs_the_ai_columns(workdir, fake_claude, capsys):
    path = workdir / "local" / "decisions.csv"
    path.write_text("uid,action\ngreenhouse:1,review me\n", encoding="utf-8")
    assert review() == 2
    assert fake_claude == []
    assert "ai_label" in capsys.readouterr().err


def test_review_reports_a_row_missing_from_the_store(workdir, reviewable, fake_claude, capsys):
    path = workdir / "local" / "decisions.csv"
    with path.open("a", encoding="utf-8", newline="") as f:
        f.write("greenhouse:999,review me,Ghost,Co,https://x.example/9,2026-12-01,,,\r\n")
    assert review() == 0
    rows = {r["uid"]: r for r in decisions(workdir)}
    assert rows["greenhouse:999"]["action"] == "review me"
    assert "greenhouse:999 is not in the postings store" in capsys.readouterr().out


def test_review_reason_gets_the_formula_guard(workdir, reviewable, monkeypatch):
    def run(cmd, prompt, cwd):
        ids = re.findall(r'<posting id="(p\d+)">', prompt)
        answers = [{"id": i, "gaps": [], "label": "maybe", "reason": "=HYPERLINK(1)"} for i in ids]
        result = {"type": "result", "is_error": False, "structured_output": {"answers": answers}}
        return 0, json.dumps(result)

    monkeypatch.setattr(aipass, "find_claude", lambda: "claude.exe")
    monkeypatch.setattr(aipass, "_run_claude", run)
    assert review() == 0
    reasons = {r["ai_reason"] for r in decisions(workdir) if r["action"] == "reviewed"}
    assert reasons == {"'=HYPERLINK(1)"}


def test_review_before_any_run_creates_no_store(workdir, fake_claude, capsys):
    path = workdir / "local" / "decisions.csv"
    path.write_text("uid,action,ai_label,ai_reason\ngreenhouse:1,review me,,\n", encoding="utf-8")
    assert review() == 0
    assert fake_claude == []
    assert not (workdir / "local" / "state").exists()
    assert "greenhouse:1 is not in the postings store" in capsys.readouterr().out
