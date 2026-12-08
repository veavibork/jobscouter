import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import requests
import responses

from jobscouter import kaggle
from jobscouter.cli import main
from jobscouter.config import load_config
from jobscouter.kaggle import FILE_URL, VIEW_URL, KaggleError
from jobscouter.sources import ashby, greenhouse, lever

FIXTURES = Path(__file__).parent / "fixtures"
REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"
VIEW = json.loads((FIXTURES / "kaggle" / "dataset_view.json").read_text(encoding="utf-8"))
GH_SAMPLE = json.loads((FIXTURES / "greenhouse" / "jobs_sample.json").read_text(encoding="utf-8"))
STORAGE_URL = "https://storage.googleapis.com/kagglesdsdata/datasets/1/2/jobs.parquet"
UUID = "0f6c2f1e-0b7e-4a52-9d55-6a1f5f3e2c11"

SCHEMA = pa.schema(
    [
        ("company", pa.string()),
        ("title", pa.string()),
        ("url", pa.string()),
        ("remote", pa.bool_()),
        ("country", pa.string()),
        ("closed_at", pa.string()),
    ]
)


def row(url, title="Data Engineer", remote=True, country="United States", closed_at=None):
    return {
        "company": "x",
        "title": title,
        "url": url,
        "remote": remote,
        "country": country,
        "closed_at": closed_at,
    }


ROWS = [
    row(f"https://jobs.lever.co/Acme/{UUID}"),
    row(f"https://jobs.lever.co/acme/{UUID}", title="Operations Analyst"),
    row("https://jobs.ashbyhq.com/fakeco/job/1b3d670c4588"),
    row("https://boards.greenhouse.io/closedco/jobs/1", closed_at="2026-11-01"),
    row("https://boards.greenhouse.io/officeco/jobs/2", remote=False),
    row("https://boards.greenhouse.io/unknownco/jobs/3", remote=None),
    row("https://boards.greenhouse.io/canadaco/jobs/4", country="Canada"),
    row("https://boards.greenhouse.io/nocountry/jobs/5", country=None),
    row("https://boards.greenhouse.io/salesco/jobs/6", title="Sales Engineer"),
    row("https://boards.greenhouse.io/designco/jobs/7", title="Product Designer"),
    row("https://example.com/careers?gh_jid=8"),
    row(f"https://jobs.lever.co/jobgether/{UUID}"),
    row("https://job-boards.greenhouse.io/globex/jobs/4001", title="Operations Analyst"),
    row(None),
    row(f"https://jobs.ashbyhq.com/initech/{UUID}", country="USA"),
    row(f"https://jobs.ashbyhq.com/titleless/{UUID}", title=None),
]


def write_parquet(path: Path, rows=ROWS) -> Path:
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), path, row_group_size=4)
    return path


@pytest.fixture
def filters():
    return load_config(REPO_CONFIG).filters


# Dataset version


@responses.activate
def test_latest_version_reads_the_saved_response():
    responses.get(VIEW_URL, json=VIEW)
    assert kaggle.latest_version(requests.Session()) == VIEW["currentVersionNumber"]


@responses.activate
@pytest.mark.parametrize(
    "reply",
    [
        {"status": 500},
        {"body": "<html>"},
        {"json": []},
        {"json": {}},
        {"json": {"currentVersionNumber": "72"}},
        {"json": {"currentVersionNumber": True}},
        {"json": {"currentVersionNumber": 0}},
        {"body": requests.ConnectionError("down")},
    ],
)
def test_a_bad_version_reply_is_an_error(reply):
    responses.get(VIEW_URL, **reply)
    with pytest.raises(KaggleError):
        kaggle.latest_version(requests.Session())


def test_the_checked_version_is_remembered(tmp_path):
    assert kaggle.last_checked(tmp_path) is None
    kaggle.remember(tmp_path, 72)
    assert kaggle.last_checked(tmp_path) == 72
    assert not list((tmp_path / "state").glob("*.tmp"))


@pytest.mark.parametrize("text", ["not json", "[]", '{"version": "72"}', '{"version": true}'])
def test_an_unreadable_state_counts_as_unchecked(tmp_path, text):
    (tmp_path / "state").mkdir()
    (tmp_path / kaggle.STATE_PATH).write_text(text, encoding="utf-8")
    assert kaggle.last_checked(tmp_path) is None


# Download


@responses.activate
def test_download_follows_the_redirect_and_reports_progress(tmp_path, monkeypatch):
    responses.get(FILE_URL, status=302, headers={"Location": STORAGE_URL})
    responses.get(STORAGE_URL, body=b"x" * 25_000_000, headers={"Content-Length": "25000000"})
    seen = []
    dest = tmp_path / "kaggle" / "jobs.parquet"
    monkeypatch.setattr(kaggle, "CHUNK_BYTES", 5_000_000)
    monkeypatch.setattr(kaggle, "PROGRESS_EVERY_BYTES", 10_000_000)
    kaggle.download(requests.Session(), dest, seen.append)
    assert dest.stat().st_size == 25_000_000
    assert seen == [
        "downloading the Kaggle file: 10 of 25 MB",
        "downloading the Kaggle file: 20 of 25 MB",
    ]
    assert not dest.with_suffix(".part").exists()


@responses.activate
def test_a_file_too_big_is_refused_before_saving(tmp_path, monkeypatch):
    monkeypatch.setattr(kaggle, "MAX_BYTES", 10)
    responses.get(FILE_URL, body=b"x" * 11)
    dest = tmp_path / "jobs.parquet"
    with pytest.raises(KaggleError, match="size limit"):
        kaggle.download(requests.Session(), dest, lambda text: None)
    assert list(tmp_path.iterdir()) == []


@responses.activate
def test_a_stream_that_runs_past_the_limit_is_cut_off(tmp_path, monkeypatch):
    monkeypatch.setattr(kaggle, "MAX_BYTES", 10)
    monkeypatch.setattr(kaggle, "_content_length", lambda resp: 0)
    responses.get(FILE_URL, body=b"x" * 11)
    dest = tmp_path / "jobs.parquet"
    with pytest.raises(KaggleError, match="size limit"):
        kaggle.download(requests.Session(), dest, lambda text: None)
    assert list(tmp_path.iterdir()) == []


@responses.activate
@pytest.mark.parametrize(
    "reply", [{"status": 404}, {"status": 500}, {"body": requests.ConnectionError("down")}]
)
def test_a_failed_download_leaves_nothing(tmp_path, reply):
    responses.get(FILE_URL, **reply)
    with pytest.raises(KaggleError):
        kaggle.download(requests.Session(), tmp_path / "jobs.parquet", lambda text: None)
    assert list(tmp_path.iterdir()) == []


# Reading the file


def test_candidates_keep_fitting_boards_only(tmp_path, filters):
    path = write_parquet(tmp_path / "jobs.parquet")
    assert kaggle.candidates(path, filters) == [
        ("ashby", "initech"),
        ("greenhouse", "globex"),
        ("lever", "Acme"),
    ]


def test_candidates_include_workday_career_sites(tmp_path, filters):
    rows = [
        row("https://irhythmtech.wd5.myworkdayjobs.com/irhythm/job/Remote---US/Analyst_JR1"),
        row("https://volarisgroup.wd3.myworkdayjobs.com/sansio/job/c5c01a2a72a9"),
        row("https://wd1.myworkdaysite.com/recruiting/parexel/Ext/job/US/Engineer_R1"),
    ]
    path = write_parquet(tmp_path / "jobs.parquet", rows)
    assert kaggle.candidates(path, filters) == [
        ("workday", "irhythmtech.wd5/irhythm"),
        ("workday", "parexel.wd1/Ext"),
    ]


def test_candidates_include_smartrecruiters_companies(tmp_path, filters):
    rows = [
        row("https://jobs.smartrecruiters.com/Acme/744000164321029-data-engineer"),
        row("https://jobs.smartrecruiters.com/oneclick-ui/company/Acme/publication/x"),
    ]
    path = write_parquet(tmp_path / "jobs.parquet", rows)
    assert kaggle.candidates(path, filters) == [("smartrecruiters", "Acme")]


def test_candidates_include_rippling_boards(tmp_path, filters):
    rows = [
        row("https://ats.rippling.com/acme/jobs/00000000-1111-4222-8333-444444444444"),
        row("https://ats.rippling.com/acme"),
    ]
    path = write_parquet(tmp_path / "jobs.parquet", rows)
    assert kaggle.candidates(path, filters) == [("rippling", "acme")]


def test_candidates_follow_the_location_filter(tmp_path, filters):
    path = write_parquet(tmp_path / "jobs.parquet")
    anywhere = filters.model_copy(
        update={"location": filters.location.model_copy(update={"remote_only": False})}
    )
    found = kaggle.candidates(path, anywhere)
    assert ("greenhouse", "officeco") in found
    assert ("greenhouse", "unknownco") in found
    assert ("greenhouse", "canadaco") not in found
    worldwide = anywhere.model_copy(
        update={"location": anywhere.location.model_copy(update={"countries": []})}
    )
    found = kaggle.candidates(path, worldwide)
    assert ("greenhouse", "canadaco") in found
    assert ("greenhouse", "nocountry") in found


def test_a_broken_file_is_an_error(tmp_path, filters):
    path = tmp_path / "jobs.parquet"
    path.write_bytes(b"not parquet")
    with pytest.raises(KaggleError, match="couldn't read"):
        kaggle.candidates(path, filters)


def test_a_file_without_the_columns_is_an_error(tmp_path, filters):
    path = tmp_path / "jobs.parquet"
    pq.write_table(pa.table({"url": ["https://jobs.lever.co/acme/1"]}), path)
    with pytest.raises(KaggleError, match="no column closed_at, country, remote, title"):
        kaggle.candidates(path, filters)


def test_missing_pyarrow_is_reported(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_pyarrow(name, *args, **kwargs):
        if name.startswith("pyarrow"):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pyarrow)
    with pytest.raises(kaggle.PyarrowMissing, match=r"pip install -e \"\.\[kaggle\]\""):
        kaggle.require_pyarrow()


# Inside run


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    config = tmp_path / "local" / "config"
    config.mkdir(parents=True)
    (config / "filters.yml").write_bytes((REPO_CONFIG / "filters.yml").read_bytes())
    watch(tmp_path, "greenhouse: [board-a, globex]\nkaggle: true\n")
    monkeypatch.chdir(tmp_path)
    return tmp_path / "local"


def watch(root: Path, text: str) -> None:
    (root / "local" / "config" / "watchlist.yml").write_text(text, encoding="utf-8")


def board_api(source, slug, body):
    responses.get(source.API_URL.format(board=slug), json=body)


def serve_kaggle(tmp_path, version=72):
    responses.get(VIEW_URL, json=VIEW | {"currentVersionNumber": version})
    data = write_parquet(tmp_path / "served.parquet").read_bytes()
    responses.get(FILE_URL, status=302, headers={"Location": STORAGE_URL})
    responses.get(STORAGE_URL, body=data)


def serve_boards():
    board_api(greenhouse, "board-a", GH_SAMPLE)
    board_api(greenhouse, "globex", GH_SAMPLE)
    board_api(lever, "Acme", [])
    board_api(ashby, "initech", {"apiVersion": "1", "jobs": []})
    responses.get(greenhouse.BOARD_URL.format(board="board-a"), json={"name": "Board A"})
    responses.get(greenhouse.BOARD_URL.format(board="globex"), json={"name": "Globex"})


def run_cli(*args):
    return main(["run", "--today", "2026-12-08", *args])


@responses.activate
def test_run_adds_new_kaggle_boards_then_fetches_them(home, tmp_path, capsys):
    serve_kaggle(tmp_path)
    serve_boards()
    assert run_cli("--progress") == 0
    out, err = capsys.readouterr()
    watchlist = (home / "config" / "watchlist.yml").read_text(encoding="utf-8")
    assert "Acme" in watchlist
    assert "initech" in watchlist
    assert watchlist.count("globex") == 1
    assert kaggle.last_checked(home) == 72
    assert not (home / kaggle.DOWNLOAD_PATH).exists()
    assert "- Kaggle: version 72: 3 boards fit, 2 new, 2 added" in out
    assert "### New boards from Kaggle" in out
    assert "- Boards fetched: 4 ok, 0 failed" in out
    assert "progress: checking Kaggle for a new version" in err
    assert "progress: reading the Kaggle file" in err
    assert "progress: checking new board 2 of 2" in err


@responses.activate
def test_a_version_already_checked_is_not_downloaded(home, tmp_path, capsys):
    kaggle.remember(home, 72)
    serve_kaggle(tmp_path)
    serve_boards()
    assert run_cli() == 0
    assert "- Kaggle: version 72 already checked" in capsys.readouterr().out
    assert not any(FILE_URL in call.request.url for call in responses.calls)


@responses.activate
def test_a_kaggle_problem_does_not_stop_the_run(home, capsys):
    responses.get(VIEW_URL, status=503)
    serve_boards()
    assert run_cli() == 0
    out = capsys.readouterr().out
    assert "- Kaggle: Kaggle dataset info: HTTP 503" in out
    assert "- Boards fetched: 2 ok, 0 failed" in out
    assert kaggle.last_checked(home) is None


@responses.activate
def test_without_pyarrow_nothing_is_downloaded(home, tmp_path, monkeypatch, capsys):
    def missing():
        raise kaggle.PyarrowMissing("reading the Kaggle file needs pyarrow")

    monkeypatch.setattr(kaggle, "require_pyarrow", missing)
    serve_kaggle(tmp_path)
    serve_boards()
    assert run_cli() == 0
    assert "- Kaggle: reading the Kaggle file needs pyarrow" in capsys.readouterr().out
    assert not any(FILE_URL in call.request.url for call in responses.calls)
    assert kaggle.last_checked(home) is None


@responses.activate
def test_dead_and_ruled_out_boards_are_not_added(home, tmp_path, capsys):
    (home / "boards.csv").write_text(
        "source,board,company,status,reason,found_via,date\n"
        "ashby,initech,Initech,ruled out,not for me,,2026-12-08\n",
        encoding="utf-8",
    )
    serve_kaggle(tmp_path)
    serve_boards()
    responses.replace(responses.GET, lever.API_URL.format(board="Acme"), status=404)
    assert run_cli() == 0
    out = capsys.readouterr().out
    watchlist = (home / "config" / "watchlist.yml").read_text(encoding="utf-8")
    assert "Acme" not in watchlist and "initech" not in watchlist
    assert "- Kaggle: version 72: 3 boards fit, 1 new, 0 added" in out
    assert kaggle.last_checked(home) == 72


@responses.activate
def test_dry_run_skips_kaggle(home, capsys):
    serve_boards()
    assert run_cli("--dry-run") == 0
    assert not any("kaggle.com" in call.request.url for call in responses.calls)


@responses.activate
def test_kaggle_is_off_unless_turned_on(home, tmp_path, capsys):
    watch(tmp_path, "greenhouse: [board-a]\n")
    serve_boards()
    assert run_cli() == 0
    assert not any("kaggle.com" in call.request.url for call in responses.calls)
    assert "Kaggle" not in capsys.readouterr().out
