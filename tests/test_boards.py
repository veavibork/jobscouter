import csv
import io
import json
import shutil
from pathlib import Path

import pytest
import responses

from jobscouter.boards import COLUMNS, BoardList, BoardsError
from jobscouter.cli import main
from jobscouter.sources import lever

FIXTURES = Path(__file__).parent / "fixtures"
REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"
LEVER_SAMPLE = json.loads((FIXTURES / "lever" / "postings_sample.json").read_text(encoding="utf-8"))
HEADER = ",".join(COLUMNS)


def row(board="acme", status="new", **kw):
    return {"source": "lever", "board": board, "company": board, "status": status} | kw


def read(path):
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))


# The file


def test_missing_file_is_an_empty_list(tmp_path):
    boards = BoardList.load(tmp_path / "boards.csv")
    assert boards.keys() == set()
    assert boards.problems == []


def test_added_rows_are_written_with_a_header(tmp_path):
    path = tmp_path / "boards.csv"
    BoardList.load(path).add([row()], found_via="link", today="2026-12-08")
    assert path.read_text(encoding="utf-8").splitlines()[0] == HEADER
    assert read(path) == [
        {
            "source": "lever",
            "board": "acme",
            "company": "acme",
            "status": "new",
            "reason": "",
            "found_via": "link",
            "date": "2026-12-08",
        }
    ]


def test_adding_keeps_every_existing_byte(tmp_path):
    path = tmp_path / "boards.csv"
    before = f'﻿{HEADER}\r\nlever,old,Old Co,ruled out,"agency, not a company",tested,2026-12-07'
    path.write_bytes(before.encode("utf-8"))
    BoardList.load(path).add([row()], found_via="link", today="2026-12-08")
    after = path.read_bytes().decode("utf-8")
    assert after.startswith(before)
    assert [r["board"] for r in read(path)] == ["old", "acme"]


def test_keys_ignore_case(tmp_path):
    path = tmp_path / "boards.csv"
    BoardList.load(path).add([row("Acme")], found_via="link", today="2026-12-08")
    assert BoardList.load(path).keys() == {("lever", "acme")}


def test_untrusted_text_gets_the_formula_guard(tmp_path):
    path = tmp_path / "boards.csv"
    rows = [row(company="=HYPERLINK(1)", reason="+1")]
    BoardList.load(path).add(rows, found_via="link", today="2026-12-08")
    saved = read(path)[0]
    assert (saved["company"], saved["reason"]) == ("'=HYPERLINK(1)", "'+1")


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ("lever,acme,Acme,maybe,,link,2026-12-08", "status"),
        ("myspace,acme,Acme,new,,link,2026-12-08", "source"),
        ("lever,,Acme,new,,link,2026-12-08", "board"),
    ],
)
def test_bad_rows_are_reported_and_skipped(tmp_path, line, problem):
    path = tmp_path / "boards.csv"
    path.write_text(f"{HEADER}\n{line}\n", encoding="utf-8")
    boards = BoardList.load(path)
    assert boards.keys() == set()
    assert len(boards.problems) == 1
    assert problem in boards.problems[0]


def test_missing_columns_are_an_error(tmp_path):
    path = tmp_path / "boards.csv"
    path.write_text("source,board\nlever,acme\n", encoding="utf-8")
    with pytest.raises(BoardsError, match="status"):
        BoardList.load(path)


def test_statuses_can_be_edited_by_hand(tmp_path):
    path = tmp_path / "boards.csv"
    path.write_text(
        f"{HEADER}\nlever,a,A,new,,link,d\nlever,b,B,quiet,,link,d\nlever,c,C,ruled out,x,link,d\n",
        encoding="utf-8",
    )
    boards = BoardList.load(path)
    assert [r["status"] for r in boards.rows] == ["new", "quiet", "ruled out"]


# The add-link command


@pytest.fixture
def home(tmp_path):
    shutil.copytree(REPO_CONFIG, tmp_path / "config")
    (tmp_path / "config" / "watchlist.yml").write_text("lever: [watched]\n", encoding="utf-8")
    return tmp_path


@responses.activate
def test_add_link_adds_new_boards_and_reports_the_rest(home, capsys):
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
    assert [r["board"] for r in read(home / "boards.csv")] == ["acme"]
    assert "Added to boards.csv: 1" in out
    assert "already watched" in out
    assert "same board as an earlier link" in out
    assert "LinkedIn" in out
    assert len(responses.calls) == 1


@responses.activate
def test_add_link_reads_links_from_a_file(home, capsys):
    responses.get(lever.API_URL.format(board="acme"), json=LEVER_SAMPLE)
    links_file = home / "links.txt"
    links_file.write_text("# saved links\n\nhttps://jobs.lever.co/acme/x\n", encoding="utf-8")
    assert main(["add-link", "--home", str(home), "--file", str(links_file)]) == 0
    assert [r["board"] for r in read(home / "boards.csv")] == ["acme"]
    out = capsys.readouterr().out
    assert "- Links: 1" in out
    assert "saved links" not in out


def test_add_link_with_nothing_new_writes_nothing(home, capsys):
    assert main(["add-link", "--home", str(home), "https://jobs.lever.co/watched/z"]) == 0
    assert not (home / "boards.csv").exists()
    assert "Added to boards.csv: 0" in capsys.readouterr().out


def test_add_link_needs_links(home, capsys):
    assert main(["add-link", "--home", str(home)]) == 2
    assert "no links" in capsys.readouterr().err


def test_add_link_needs_the_personal_folder(tmp_path, capsys):
    assert main(["add-link", "--home", str(tmp_path / "nope"), "https://jobs.lever.co/a"]) == 2
    assert "watchlist.yml" in capsys.readouterr().err
