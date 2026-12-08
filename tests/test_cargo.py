import csv
import io
import json
import re
from pathlib import Path

import pytest
import requests
import responses

from jobscouter import cargo
from jobscouter.cargo import PAGE_URL, CargoError, Row
from jobscouter.cli import main
from jobscouter.config import load_config
from jobscouter.sources import ashby, greenhouse

FIXTURES = Path(__file__).parent / "fixtures"
REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"
PAGE = (FIXTURES / "cargo" / "jobs_page.html").read_text(encoding="utf-8")
GH_SAMPLE = json.loads((FIXTURES / "greenhouse" / "jobs_sample.json").read_text(encoding="utf-8"))
GH_JOB = GH_SAMPLE["jobs"][0]
UUID = "00000000-1111-4222-8333-444444444444"
BOARD_APIS = (
    r"https://(boards-api\.greenhouse\.io/v1/boards|api\.lever\.co/v0/postings"
    r"|api\.ashbyhq\.com/posting-api/job-board)/"
)


def item(title="GTM Engineer", url=None, company="Acme", domain="acme.io", **extra):
    row = {
        "companyName": company,
        "companyDomain": domain,
        "jobTitle": title,
        "jobUrl": url or f"https://jobs.ashbyhq.com/acme/{UUID}",
        "jobLocation": "remote",
        "country": "United States",
    }
    return row | extra


def make_page(items, updated="2026-12-07"):
    ld = json.dumps({"@context": "https://schema.org", "@type": "Dataset", "dateModified": updated})
    jobs = json.dumps({"jobs": items}, separators=(",", ":"))
    chunk = json.dumps([1, f'1c:["$","$L27",null,{jobs}]\n'])
    return (
        f'<html><script type="application/ld+json">{ld}</script>'
        f"<script>self.__next_f.push({chunk})</script></html>"
    )


def ashby_board(slug, titles):
    jobs = [
        {"id": f"{UUID[:-2]}{n:02d}", "title": t, "jobUrl": f"https://jobs.ashbyhq.com/{slug}/{n}"}
        for n, t in enumerate(titles)
    ]
    responses.get(ashby.API_URL.format(board=slug), json={"apiVersion": "1", "jobs": jobs})


def nothing_else(*served):
    # 404 for every board API call except the board URLs a test serves.
    skip = "|".join(re.escape(s) for s in served) or "(?!)"
    pattern = re.compile(rf"(?!(?:{skip})(?:\?|$))" + BOARD_APIS + ".*")
    responses.add(responses.GET, pattern, status=404)


def ash(slug):
    return ashby.API_URL.format(board=slug)


@pytest.fixture
def filters():
    return load_config(REPO_CONFIG).filters


# Reading the page


def test_the_saved_page_is_read():
    page = cargo.parse(PAGE)
    assert page.updated == "2026-12-07"
    assert len(page.rows) == 58
    sanity = next(r for r in page.rows if r.company == "Sanity")
    assert sanity == Row(
        company="Sanity",
        domain="sanity.io",
        title="Senior GTM Engineer, Systems Engineering",
        url="https://jobs.ashbyhq.com/sanity/6cb743de-5d19-43d2-837e-c60cf4dc449b",
        work_mode="remote",
        country="United States",
    )


def test_bad_rows_are_skipped_and_repeats_dropped():
    items = [
        item(),
        item(),
        "x",
        item(title=""),
        item(url="javascript:alert(1)"),
        item(title=7),
        item(title="Line\nbreak", url="https://acme.io/2", company=None),
    ]
    rows = cargo.parse(make_page(items)).rows
    assert [r.title for r in rows] == ["GTM Engineer", "Line break"]
    assert rows[1].company == ""


@pytest.mark.parametrize(
    "html",
    [
        make_page([item()], updated="soon"),
        make_page([item()], updated="2026-13-45"),
        make_page([item()]).replace('"Dataset"', '"WebSite"'),
        "<html></html>",
    ],
)
def test_a_page_without_its_update_date_is_an_error(html):
    with pytest.raises(CargoError, match="update date"):
        cargo.parse(html)


@pytest.mark.parametrize("html", [make_page([]), make_page(["x"]), make_page([item()])[:-60]])
def test_a_page_without_jobs_is_an_error(html):
    with pytest.raises(CargoError, match="any jobs"):
        cargo.parse(html)


@responses.activate
def test_the_page_is_fetched_with_a_size_limit(monkeypatch):
    responses.get(PAGE_URL, body=PAGE)
    assert cargo.fetch_page(requests.Session()) == PAGE
    monkeypatch.setattr(cargo, "MAX_BYTES", 100)
    with pytest.raises(CargoError, match="size limit"):
        cargo.fetch_page(requests.Session())


@responses.activate
def test_a_failed_page_is_an_error():
    responses.get(PAGE_URL, status=503)
    with pytest.raises(CargoError, match="HTTP 503"):
        cargo.fetch_page(requests.Session())


def test_fitting_rows_follow_the_title_and_location_filters(filters):
    fits = cargo.fitting(cargo.parse(PAGE).rows, filters)
    assert len(fits) == 10
    assert all(r.work_mode == "remote" and r.country == "United States" for r in fits)
    rows = [Row("A", "", "GTM Intern", "https://x", "remote", "United States")]
    assert cargo.fitting(rows, filters) == []


# Placing rows on boards


def place(rows, ruled_out=None):
    return cargo.place(rows, ruled_out or {}, requests.Session(), lambda text: None)


def row(url, title="GTM Engineer", company="Acme", domain="acme.io"):
    return Row(company, domain, title, url, "remote", "United States")


def test_board_links_give_their_board_without_requests():
    placed = place([row(f"https://jobs.ashbyhq.com/Acme/{UUID}"), row("https://jobs.lever.co/b/x")])
    assert placed.boards == [("ashby", "Acme"), ("lever", "b")]
    assert placed.unplaced == []


@responses.activate
def test_a_linkedin_job_is_placed_when_a_guessed_board_has_its_title():
    ashby_board("acme", ["Senior GTM Engineer (Remote)"])
    nothing_else(ash("acme"))
    placed = place([row("https://www.linkedin.com/jobs/view/1/", title="Senior GTM Engineer")])
    assert placed.boards == [("ashby", "acme")]


@responses.activate
def test_a_guessed_board_without_the_title_is_not_used():
    ashby_board("acme", ["Designer"])
    nothing_else(ash("acme"))
    placed = place([row("https://www.linkedin.com/jobs/view/1/")])
    assert placed.boards == []
    [(_, reason)] = placed.unplaced
    assert reason == "not confirmed: ashby:acme has 1 jobs, none with this title"


@responses.activate
def test_a_company_on_no_board_says_what_was_tried():
    nothing_else()
    placed = place([row("https://careers.acme.io/1", domain="acme-hq.com")])
    [(_, reason)] = placed.unplaced
    assert (
        reason
        == "not on Greenhouse, Lever or Ashby (tried acme, acmehqcom, acme-hq-com, acmehq, acme-hq)"
    )  # noqa: E501


@responses.activate
def test_an_embedded_job_is_confirmed_by_its_id():
    responses.get(greenhouse.API_URL.format(board="lattice"), json=GH_SAMPLE)
    nothing_else(greenhouse.API_URL.format(board="lattice"))
    url = f"https://lattice.com/job?gh_jid={GH_JOB['id']}"
    placed = place([row(url, title="Something else", company="Lattice Inc", domain="")])
    assert placed.boards == [("greenhouse", "lattice")]


@responses.activate
def test_boards_are_fetched_once_per_run():
    ashby_board("acme", ["GTM Engineer"])
    nothing_else(ash("acme"))
    rows = [row(f"https://www.linkedin.com/jobs/view/{n}/") for n in range(3)]
    placed = place(rows)
    assert placed.boards == [("ashby", "acme")]
    ashby_calls = [c for c in responses.calls if "ashbyhq" in c.request.url]
    assert len(ashby_calls) == 1


@responses.activate
def test_ruled_out_guesses_are_not_fetched():
    nothing_else()
    place([row("https://www.linkedin.com/jobs/view/1/")], {("ashby", "acme"): "no"})
    assert ashby.API_URL.format(board="acme") not in [
        c.request.url.split("?")[0] for c in responses.calls
    ]


@responses.activate
def test_a_board_that_fails_is_noted():
    responses.get(ashby.API_URL.format(board="acme"), status=500)
    nothing_else(ash("acme"))
    [(_, reason)] = place([row("https://www.linkedin.com/jobs/view/1/")]).unplaced
    assert "ashby:acme couldn't be checked" in reason


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("https://apply.workable.com/j/EB4F", "Workable board: not supported"),
        ("https://acme.wd1.myworkdayjobs.com/", "Workday link without a board in it"),
        ("https://ats.rippling.com/acme", "Rippling link without a board in it"),
    ],
)
def test_other_systems_are_unplaced_without_requests(url, reason):
    assert place([row(url)]).unplaced == [(row(url), reason)]


# Files


def test_unplaced_jobs_are_added_to_the_file_once(tmp_path):
    first = (row("https://x.io/1", title="=HYPERLINK(1)"), "Workable board: not supported")
    second = (row("https://x.io/2"), "not confirmed")
    assert cargo.save_unplaced(tmp_path, [first], "2026-12-08") == 1
    assert cargo.save_unplaced(tmp_path, [first, second], "2026-12-09") == 1
    text = (tmp_path / cargo.UNPLACED_PATH).read_text(encoding="utf-8")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert [r["link"] for r in rows] == ["https://x.io/1", "https://x.io/2"]
    assert rows[0]["title"] == "'=HYPERLINK(1)"
    assert rows[0]["found"] == "2026-12-08"
    assert rows[1]["reason"] == "not confirmed"


def test_rows_the_user_edited_are_kept(tmp_path):
    path = tmp_path / cargo.UNPLACED_PATH
    path.write_text(
        "found,company,domain,title,link,reason\nd,A,,T,https://x.io/1,mine", encoding="utf-8"
    )  # noqa: E501
    cargo.save_unplaced(tmp_path, [(row("https://x.io/2"), "new")], "2026-12-09")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[1] == "d,A,,T,https://x.io/1,mine"
    assert lines[2].endswith("https://x.io/2,new")


def test_nothing_new_writes_nothing(tmp_path):
    assert cargo.save_unplaced(tmp_path, [], "2026-12-08") == 0
    assert not (tmp_path / cargo.UNPLACED_PATH).exists()


def test_the_checked_update_and_links_are_remembered(tmp_path):
    assert cargo.last_checked(tmp_path) == {}
    cargo.remember(tmp_path, "2026-12-07", {"https://b", "https://a"})
    state = cargo.last_checked(tmp_path)
    assert state["updated"] == "2026-12-07"
    assert cargo.seen_links(state) == {"https://a", "https://b"}


@pytest.mark.parametrize(
    "text", ["not json", "[]", '{"links": "x"}', '{"links": [1, "https://a"]}']
)
def test_an_unreadable_state_is_treated_as_empty(tmp_path, text):
    (tmp_path / "state").mkdir()
    (tmp_path / cargo.STATE_PATH).write_text(text, encoding="utf-8")
    assert cargo.seen_links(cargo.last_checked(tmp_path)) <= {"https://a"}


# Inside run


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    config = tmp_path / "local" / "config"
    config.mkdir(parents=True)
    (config / "filters.yml").write_bytes((REPO_CONFIG / "filters.yml").read_bytes())
    (config / "watchlist.yml").write_text("greenhouse: [board-a]\ncargo: true\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path / "local"


def serve(items, updated="2026-12-07"):
    responses.get(PAGE_URL, body=make_page(items, updated))
    responses.get(greenhouse.API_URL.format(board="board-a"), json=GH_SAMPLE)
    responses.get(greenhouse.BOARD_URL.format(board="board-a"), json={"name": "Board A"})


RUN_ITEMS = [
    item(url=f"https://jobs.ashbyhq.com/initech/{UUID}", company="Initech"),
    item(url="https://www.linkedin.com/jobs/view/1/", company="Globex", domain="globex.com"),
    item(url="https://apply.workable.com/j/1", company="Hooli", domain="hooli.com"),
    item(url="https://jobs.lever.co/board-a/x", title="Designer"),
]


def run_cli(*args):
    return main(["run", "--today", "2026-12-08", *args])


@responses.activate
def test_run_adds_cargo_boards_and_lists_the_rest(home, capsys):
    serve(RUN_ITEMS)
    ashby_board("initech", ["GTM Engineer"])
    nothing_else(ash("initech"), greenhouse.API_URL.format(board="board-a"))
    assert run_cli("--progress") == 0
    out, err = capsys.readouterr()
    assert "initech" in (home / "config" / "watchlist.yml").read_text(encoding="utf-8")
    assert "- Cargo: update of 2026-12-07: 3 new jobs fit, 1 boards, 1 new, 1 added" in out
    assert "2 jobs listed in cargo_unplaced.csv" in out
    assert "### New boards from Cargo" in out
    assert "- Boards fetched: 2 ok, 0 failed" in out
    assert "progress: placing Cargo job 3 of 3" in err
    unplaced = (home / cargo.UNPLACED_PATH).read_text(encoding="utf-8")
    assert "Globex" in unplaced and "Workable board: not supported" in unplaced
    assert cargo.last_checked(home)["updated"] == "2026-12-07"


@responses.activate
def test_an_update_already_checked_is_skipped(home, capsys):
    cargo.remember(home, "2026-12-07", set())
    serve(RUN_ITEMS)
    assert run_cli() == 0
    assert "- Cargo: update of 2026-12-07 already checked" in capsys.readouterr().out
    assert not any("ashbyhq" in c.request.url for c in responses.calls)


@responses.activate
def test_jobs_seen_in_an_earlier_update_are_skipped(home, capsys):
    cargo.remember(home, "2026-11-30", {r["jobUrl"] for r in RUN_ITEMS})
    serve(RUN_ITEMS)
    assert run_cli() == 0
    assert "0 new jobs fit" in capsys.readouterr().out
    assert not (home / cargo.UNPLACED_PATH).exists()
    assert cargo.last_checked(home)["updated"] == "2026-12-07"


@responses.activate
def test_a_cargo_problem_does_not_stop_the_run(home, capsys):
    serve(RUN_ITEMS)
    responses.replace(responses.GET, PAGE_URL, body="<html>new design</html>")
    assert run_cli() == 0
    out = capsys.readouterr().out
    assert "- Cargo: couldn't find the Cargo page's update date" in out
    assert "- Boards fetched: 1 ok, 0 failed" in out
    assert cargo.last_checked(home) == {}


@responses.activate
def test_dry_run_skips_cargo(home, capsys):
    serve(RUN_ITEMS)
    assert run_cli("--dry-run") == 0
    assert "Cargo" not in capsys.readouterr().out
    assert not any(c.request.url.startswith(PAGE_URL) for c in responses.calls)


@responses.activate
def test_cargo_is_off_unless_turned_on(home, capsys):
    (home / "config" / "watchlist.yml").write_text("greenhouse: [board-a]\n", encoding="utf-8")
    serve(RUN_ITEMS)
    assert run_cli() == 0
    assert not any(c.request.url.startswith(PAGE_URL) for c in responses.calls)
