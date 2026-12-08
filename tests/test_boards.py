import json
import shutil
from pathlib import Path

import pytest
import responses
import yaml

from jobscouter.boards import COLUMNS, BoardList, BoardsError
from jobscouter.cli import main
from jobscouter.sources import lever

FIXTURES = Path(__file__).parent / "fixtures"
REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"
LEVER_SAMPLE = json.loads((FIXTURES / "lever" / "postings_sample.json").read_text(encoding="utf-8"))
HEADER = ",".join(COLUMNS)


# The ruled-out list


def test_missing_file_is_an_empty_list(tmp_path):
    boards = BoardList.load(tmp_path / "boards.csv")
    assert boards.ruled_out() == {}
    assert boards.problems == []


def test_ruled_out_boards_are_read_with_their_reason(tmp_path):
    path = tmp_path / "boards.csv"
    path.write_bytes(f"﻿{HEADER}\r\nlever,Old,Old Co,ruled out,an agency,tested,d\r\n".encode())
    assert BoardList.load(path).ruled_out() == {("lever", "old"): "an agency"}


def test_smartrecruiters_boards_can_be_ruled_out(tmp_path):
    path = tmp_path / "boards.csv"
    path.write_text(f"{HEADER}\nsmartrecruiters,Acme,Acme,ruled out,no,,d\n", encoding="utf-8")
    assert BoardList.load(path).ruled_out() == {("smartrecruiters", "acme"): "no"}


def test_rippling_boards_can_be_ruled_out(tmp_path):
    path = tmp_path / "boards.csv"
    path.write_text(f"{HEADER}\nrippling,Acme,Acme,ruled out,no,,d\n", encoding="utf-8")
    assert BoardList.load(path).ruled_out() == {("rippling", "acme"): "no"}


def test_workday_boards_can_be_ruled_out(tmp_path):
    path = tmp_path / "boards.csv"
    path.write_text(f"{HEADER}\nworkday,acme.wd5/Ext,Acme,ruled out,no,,d\n", encoding="utf-8")
    assert BoardList.load(path).ruled_out() == {("workday", "acme.wd5/ext"): "no"}


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("lever,acme,Acme,maybe,,link,d", "status"),
        ("lever,acme,Acme,quiet,,link,d", "watchlist.yml"),
        ("myspace,acme,Acme,ruled out,,link,d", "source"),
        ("lever,,Acme,ruled out,,link,d", "board"),
        ("workday,acme,Acme,ruled out,,link,d", "board"),
        ("lever,acme.wd5/Ext,Acme,ruled out,,link,d", "board"),
    ],
)
def test_bad_rows_are_reported_and_skipped(tmp_path, line, problem):
    path = tmp_path / "boards.csv"
    path.write_text(f"{HEADER}\n{line}\n", encoding="utf-8")
    boards = BoardList.load(path)
    assert boards.ruled_out() == {}
    assert len(boards.problems) == 1
    assert problem in boards.problems[0]


def test_missing_columns_are_an_error(tmp_path):
    path = tmp_path / "boards.csv"
    path.write_text("source,board\nlever,acme\n", encoding="utf-8")
    with pytest.raises(BoardsError, match="status"):
        BoardList.load(path)


# The add-link command


@pytest.fixture
def home(tmp_path):
    shutil.copytree(REPO_CONFIG, tmp_path / "config")
    (tmp_path / "config" / "watchlist.yml").write_text(
        "# my boards\nlever: [watched]\n", encoding="utf-8"
    )
    return tmp_path


def watchlist(home):
    return yaml.safe_load((home / "config" / "watchlist.yml").read_text(encoding="utf-8"))


@responses.activate
def test_add_link_watches_new_boards_and_reports_the_rest(home, capsys):
    responses.get(lever.API_URL.format(board="acme"), json=LEVER_SAMPLE)
    code = main(
        [
            "add-link",
            "--home",
            str(home),
            "https://jobs.lever.co/acme/x",
            "https://jobs.lever.co/acme/y",
            "https://jobs.lever.co/watched/z",
            "https://www.linkedin.com/jobs/view/1/",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert watchlist(home)["lever"] == ["watched", "acme"]
    assert (home / "config" / "watchlist.yml").read_text(encoding="utf-8").startswith("# my boards")
    assert "Added to watchlist.yml: 1" in out
    assert "already watched" in out
    assert "same board as an earlier link" in out
    assert "LinkedIn" in out
    assert len(responses.calls) == 1
    assert not (home / "boards.csv").exists()


@responses.activate
def test_add_link_reads_links_from_a_file(home, capsys):
    responses.get(lever.API_URL.format(board="acme"), json=LEVER_SAMPLE)
    links_file = home / "links.txt"
    links_file.write_text("# saved links\n\nhttps://jobs.lever.co/acme/x\n", encoding="utf-8")
    assert main(["add-link", "--home", str(home), "--file", str(links_file)]) == 0
    assert watchlist(home)["lever"] == ["watched", "acme"]
    out = capsys.readouterr().out
    assert "- Links: 1" in out
    assert "saved links" not in out


def test_add_link_skips_ruled_out_boards(home, capsys):
    (home / "boards.csv").write_text(
        f"{HEADER}\nlever,acme,Acme,ruled out,an agency,tested,d\n", encoding="utf-8"
    )
    assert main(["add-link", "--home", str(home), "https://jobs.lever.co/acme/x"]) == 0
    assert "ruled out in boards.csv (an agency)" in capsys.readouterr().out
    assert watchlist(home)["lever"] == ["watched"]


def test_add_link_with_nothing_new_changes_nothing(home, capsys):
    before = (home / "config" / "watchlist.yml").read_bytes()
    assert main(["add-link", "--home", str(home), "https://jobs.lever.co/watched/z"]) == 0
    assert (home / "config" / "watchlist.yml").read_bytes() == before
    assert "Added to watchlist.yml: 0" in capsys.readouterr().out


@responses.activate
def test_add_link_reports_a_watchlist_it_cannot_edit(home, capsys):
    responses.get(lever.API_URL.format(board="acme"), json=LEVER_SAMPLE)
    path = home / "config" / "watchlist.yml"
    path.write_text("lever: &mine [watched]\n", encoding="utf-8")
    assert main(["add-link", "--home", str(home), "https://jobs.lever.co/acme/x"]) == 1
    captured = capsys.readouterr()
    assert "lever: acme" in captured.err
    assert "Added to watchlist.yml: 0" in captured.out
    assert path.read_text(encoding="utf-8") == "lever: &mine [watched]\n"


def test_add_link_needs_links(home, capsys):
    assert main(["add-link", "--home", str(home)]) == 2
    assert "no links" in capsys.readouterr().err


def test_add_link_needs_the_personal_folder(tmp_path, capsys):
    assert main(["add-link", "--home", str(tmp_path / "nope"), "https://jobs.lever.co/a"]) == 2
    assert "watchlist.yml" in capsys.readouterr().err
