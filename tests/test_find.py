import json
import re
from pathlib import Path

import pytest
import requests
import responses

from jobscouter import find
from jobscouter.cli import main
from jobscouter.sources import BoardNotFound, ashby, greenhouse, lever
from jobscouter.sources._fetch import RETRY_WAITS

FIXTURES = Path(__file__).parent / "fixtures"
GH_SAMPLE = json.loads((FIXTURES / "greenhouse" / "jobs_sample.json").read_text(encoding="utf-8"))
ASHBY_SAMPLE = json.loads(
    (FIXTURES / "ashby" / "job_board_sample.json").read_text(encoding="utf-8")
)
GH_BOARD = json.loads((FIXTURES / "greenhouse" / "board_remote.json").read_text(encoding="utf-8"))
ASHBY_EMPTY = json.loads((FIXTURES / "ashby" / "empty_board.json").read_text(encoding="utf-8"))
NOT_FOUND = {
    greenhouse: {"status": 404, "error": "Job not found"},
    lever: {"ok": False, "error": "Document not found"},
    ashby: {},
}


def board(source, slug, data, status=200):
    responses.get(source.API_URL.format(board=slug), json=data, status=status)


def nothing_else():
    for source, body in NOT_FOUND.items():
        prefix = re.escape(source.API_URL.split("{board}")[0])
        responses.get(re.compile(prefix + ".*"), json=body, status=404)


@pytest.mark.parametrize(
    ("name", "guesses"),
    [
        ("Acme", ["acme"]),
        ("Blue Sky", ["bluesky", "blue-sky"]),
        ("Vector9.ai", ["vector9ai", "vector9-ai", "vector9"]),
        ("Orbit.io", ["orbitio", "orbit-io", "orbit"]),
        ("7Seas", ["7seas"]),
        ("  Gecko   Health ", ["geckohealth", "gecko-health"]),
        ("!!!", []),
    ],
)
def test_board_name_guesses(name, guesses):
    assert find.guesses(name) == guesses


@pytest.mark.parametrize("source", [greenhouse, lever, ashby])
@responses.activate
def test_a_missing_board_is_board_not_found(source):
    board(source, "nope", NOT_FOUND[source], status=404)
    with pytest.raises(BoardNotFound):
        source.fetch("nope", session=requests.Session())


@responses.activate
def test_finds_boards_on_any_source():
    board(greenhouse, "acme", GH_SAMPLE)
    board(ashby, "globex", ASHBY_SAMPLE)
    nothing_else()
    results = find.find_boards(["Acme", "Globex"])
    assert [(r.name, r.boards) for r in results] == [
        ("Acme", [("greenhouse", "acme", len(GH_SAMPLE["jobs"]), "")]),
        ("Globex", [("ashby", "globex", len(ASHBY_SAMPLE["jobs"]), "")]),
    ]


@responses.activate
def test_tries_the_next_guess_on_each_source():
    board(greenhouse, "blue-sky", GH_SAMPLE)
    nothing_else()
    [result] = find.find_boards(["Blue Sky"])
    assert result.boards == [("greenhouse", "blue-sky", len(GH_SAMPLE["jobs"]), "")]


@responses.activate
def test_an_empty_board_is_reported_apart():
    board(ashby, "hooli", ASHBY_EMPTY)
    nothing_else()
    [result] = find.find_boards(["Hooli"])
    assert result.boards == []
    assert result.empty == [("ashby", "hooli")]


@responses.activate
def test_a_board_that_cannot_be_checked_is_an_error_not_a_miss():
    for _ in range(1 + len(RETRY_WAITS)):
        board(greenhouse, "umbrella", {}, status=503)
    nothing_else()
    [result] = find.find_boards(["Umbrella"])
    assert result.boards == []
    assert result.errors == ["greenhouse board 'umbrella': HTTP 503"]


@responses.activate
def test_find_command_prints_a_watchlist_block_and_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    board(greenhouse, "acme", GH_SAMPLE)
    board(ashby, "globex", ASHBY_SAMPLE)
    board(ashby, "hooli", ASHBY_EMPTY)
    nothing_else()
    assert main(["find", "Acme", "Globex", "Hooli", "Umbrella"]) == 0
    out = capsys.readouterr().out
    assert f"- Acme: greenhouse:acme ({len(GH_SAMPLE['jobs'])} jobs)" in out
    assert "- Hooli: ashby:hooli has a board with 0 jobs" in out
    assert "- Umbrella: not on Greenhouse, Lever or Ashby (tried umbrella)" in out
    assert "greenhouse: [acme]\nashby: [globex]\n" in out
    assert list(tmp_path.iterdir()) == []


@responses.activate
def test_greenhouse_board_name_is_shown_so_a_wrong_company_stands_out(capsys):
    board(greenhouse, "remote", GH_SAMPLE)
    responses.get(greenhouse.BOARD_URL.format(board="remote"), json=GH_BOARD)
    nothing_else()
    assert main(["find", "Remote"]) == 0
    out = capsys.readouterr().out
    count = len(GH_SAMPLE["jobs"])
    named = 'board name "General Assembly Remote Jobs"'
    assert f"- Remote: greenhouse:remote ({count} jobs, {named})" in out


@responses.activate
def test_board_name_is_plain_text_and_optional():
    responses.get(greenhouse.BOARD_URL.format(board="a"), json={"name": "Acme\x1b[2J\nCo"})
    responses.get(greenhouse.BOARD_URL.format(board="b"), status=500)
    responses.get(greenhouse.BOARD_URL.format(board="c"), json={"name": 7})
    session = requests.Session()
    assert greenhouse.board_name("a", session) == "Acme[2J Co"
    assert greenhouse.board_name("b", session) == ""
    assert greenhouse.board_name("c", session) == ""
