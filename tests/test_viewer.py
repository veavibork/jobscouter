import csv
import http.client
import io
import json
import sys
import threading
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.parse import quote

import pytest

from jobscouter import viewer
from jobscouter.decisions import ACTIONS, IN_PROGRESS, Decisions
from jobscouter.posting import Pay, PayInterval, Posting
from jobscouter.store import PostingStore
from jobscouter.viewer import SECURITY_HEADERS, make_server

KEY = "k" * 43
REPO_CONFIG = Path(__file__).resolve().parent.parent / "config"


def posting(n=1, title="Data Analyst", description="Build dashboards.", **kw) -> Posting:
    fields = {
        "source": "greenhouse",
        "source_id": str(n),
        "company": "Example Co",
        "title": title,
        "url": f"https://example.com/jobs/{n}",
        "location": "Remote, United States",
        "remote": True,
        "description": description,
    }
    fields.update(kw)
    return Posting(**fields)


def seed(home: Path, today="2026-12-07") -> None:
    pay = (Pay(min=100000, max=150000, currency="USD", interval=PayInterval.YEAR),)
    board = {
        "greenhouse:example": [
            posting(1, pay=pay, posted="2026-12-01"),
            posting(
                2,
                title="Analyst <script>x</script>",
                description="Pay is $50/hr. Candidates must be willing to relocate to Boston.",
            ),
            posting(3, location="London", remote=False, country="GB"),
        ]
    }
    with closing(PostingStore.open(home / "state" / "postings.db")) as store:
        store.save_fetch(board, "2026-12-06")
        store.save_fetch({"greenhouse:example": board["greenhouse:example"][:2]}, today)
    decisions = Decisions.load(home / "decisions.csv")
    decisions.append(board["greenhouse:example"], "2026-12-06")


@pytest.fixture
def server(tmp_path):
    seed(tmp_path)
    srv = make_server(tmp_path, port=0, key=KEY)
    thread = threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def request(server, path, method="GET", host=None, headers=None, body=None):
    port = server.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    sent = {"Host": f"127.0.0.1:{port}" if host is None else host} | (headers or {})
    conn.request(method, path, body=body, headers=sent)
    response = conn.getresponse()
    body = response.read()
    conn.close()
    return response, body


def api(server, path):
    response, body = request(server, f"/{KEY}/api/{path}")
    assert response.status == 200
    return json.loads(body)


# Who can reach it


def test_server_listens_on_localhost_only(server):
    assert server.server_address[0] == "127.0.0.1"


def test_page_is_served_under_the_key(server):
    response, body = request(server, f"/{KEY}/")
    assert response.status == 200
    assert response.getheader("Content-Type").startswith("text/html")
    assert b'<script src="app.js"' in body


@pytest.mark.parametrize("path", ["/", "/app.js", f"/{'x' * 43}/", f"/{KEY}", f"/{KEY}x/"])
def test_wrong_or_missing_key_is_not_found(server, path):
    assert request(server, path)[0].status == 404


@pytest.mark.parametrize(
    "path",
    [f"/{KEY}/../{KEY}/", f"/{KEY}/viewer.py", f"/{KEY}/%2e%2e/viewer.py", f"/{KEY}/web/app.js"],
)
def test_only_known_files_are_served(server, path):
    assert request(server, path)[0].status == 404


@pytest.mark.parametrize("host", ["evil.example", "evil.example:80", "127.0.0.1:1", ""])
def test_other_hosts_are_refused(server, host):
    response, _ = request(server, f"/{KEY}/", host=host)
    assert response.status == 403


def test_localhost_name_is_accepted(server):
    port = server.server_address[1]
    assert request(server, f"/{KEY}/", host=f"localhost:{port}")[0].status == 200


def test_only_actions_can_be_changed(server):
    for method in ("POST", "PUT", "DELETE"):
        assert request(server, f"/{KEY}/api/postings", method=method)[0].status == 405
    for method in ("PUT", "DELETE"):
        assert request(server, f"/{KEY}/api/action", method=method)[0].status == 405


@pytest.mark.parametrize("path", [f"/{KEY}/", f"/{KEY}/app.js", f"/{KEY}/api/postings", "/nope"])
def test_security_headers_on_every_response(server, path):
    response, _ = request(server, path)
    for name, value in SECURITY_HEADERS.items():
        assert response.getheader(name) == value
    csp = response.getheader("Content-Security-Policy")
    assert "default-src 'none'" in csp
    assert "script-src 'self'" in csp
    assert "unsafe-inline" not in csp
    assert response.getheader("Referrer-Policy") == "no-referrer"


def test_description_breaks_long_words_to_fit_the_window():
    css = (Path(viewer.__file__).parent / "web" / "app.css").read_text(encoding="utf-8")
    rule = css.split(".description {", 1)[1].split("}", 1)[0]
    assert "overflow-wrap: anywhere;" in rule


def test_static_files_have_the_right_types(server):
    js, _ = request(server, f"/{KEY}/app.js")
    css, _ = request(server, f"/{KEY}/app.css")
    assert js.getheader("Content-Type").startswith("text/javascript")
    assert css.getheader("Content-Type").startswith("text/css")
    icon, body = request(server, f"/{KEY}/favicon.ico")
    assert icon.getheader("Content-Type") == "image/x-icon"
    assert body[:4] == b"\x00\x00\x01\x00"


# What it shows


def test_postings_join_decisions_and_the_store(server):
    rows = {r["uid"]: r for r in api(server, "postings")["postings"]}
    assert set(rows) == {"greenhouse:1", "greenhouse:2", "greenhouse:3"}
    first = rows["greenhouse:1"]
    assert first["title"] == "Data Analyst"
    assert first["action"] == "open"
    assert first["shown"] == "2026-12-06"
    assert first["posted"] == "2026-12-01"
    assert first["pay"] == "$100,000–$150,000/yr"
    assert first["best_annual"] == 150000
    assert first["verdict"] == "US"
    assert first["gone_since"] is None
    assert "description" not in first


def test_gone_postings_are_marked(server):
    rows = {r["uid"]: r for r in api(server, "postings")["postings"]}
    assert rows["greenhouse:3"]["gone_since"] == "2026-12-07"
    assert rows["greenhouse:3"]["verdict"] == "outside US"


def test_pay_from_description_is_shown(server):
    rows = {r["uid"]: r for r in api(server, "postings")["postings"]}
    assert rows["greenhouse:2"]["pay"] == "$50/hr (from description)"


def test_rows_carry_short_pay_arrangement_and_snippet(server):
    rows = {r["uid"]: r for r in api(server, "postings")["postings"]}
    assert rows["greenhouse:1"]["pay_short"] == "$100,000–$150,000/yr"
    assert rows["greenhouse:2"]["pay_short"] == "$50/hr"
    assert rows["greenhouse:3"]["pay_short"] == "pay not listed"
    assert [rows[f"greenhouse:{n}"]["arrangement"] for n in (1, 2, 3)] == [
        "remote",
        "possibly hybrid",
        "hybrid or office",
    ]
    assert rows["greenhouse:1"]["snippet"] == "Build dashboards."


def usd_range(low, high, label=""):
    return Pay(min=low, max=high, currency="USD", interval=PayInterval.YEAR, label=label)


@pytest.mark.parametrize(
    ("pay", "minimum", "expected"),
    [
        (
            (usd_range(172000, 181500, "CO, DE"), usd_range(156000, 164500, "AL, AK")),
            145000,
            "$156,000–$164,500/yr",
        ),
        (
            (usd_range(132250, 162438, "SF & NYC"), usd_range(115000, 141250, "US")),
            145000,
            "$132,250–$162,438/yr",
        ),
        (
            (usd_range(80000, 100000, "US"), usd_range(90000, 120000, "NY")),
            145000,
            "$90,000–$120,000/yr",
        ),
        ((), 145000, "pay not listed"),
        (
            (Pay(min=50000, max=60000, currency="EUR", interval=PayInterval.YEAR),),
            0,
            "not listed in USD",
        ),
    ],
)
def test_short_pay_shows_one_range(pay, minimum, expected):
    assert viewer.short_pay(posting(1, pay=pay), minimum) == expected


@pytest.mark.parametrize(
    ("remote", "level", "expected"),
    [
        (True, None, "remote"),
        (True, "weak", "possibly hybrid"),
        (True, "strong", "hybrid or office"),
        (False, None, "hybrid or office"),
        (None, None, "not stated"),
    ],
)
def test_arrangement(remote, level, expected):
    assert viewer.arrangement(remote, level) == expected


def test_short_pay_uses_the_users_minimum(tmp_path):
    seed(tmp_path)
    (tmp_path / "config").mkdir()
    for name in ("filters.yml", "watchlist.yml"):
        (tmp_path / "config" / name).write_bytes((REPO_CONFIG / name).read_bytes())
    assert viewer.minimum_pay(tmp_path) == 100000
    assert viewer.minimum_pay(tmp_path / "nowhere") == 0


def test_possible_office_requirement_is_shown_with_its_sentence(server):
    rows = {r["uid"]: r for r in api(server, "postings")["postings"]}
    assert rows["greenhouse:2"]["hybrid"] == "weak"
    assert (
        rows["greenhouse:2"]["hybrid_evidence"]
        == "Candidates must be willing to relocate to Boston."
    )
    assert rows["greenhouse:1"]["hybrid"] == ""
    assert rows["greenhouse:1"]["hybrid_evidence"] == ""


def test_untrusted_text_is_sent_as_plain_json(server):
    response, body = request(server, f"/{KEY}/api/postings")
    assert response.getheader("Content-Type") == "application/json; charset=utf-8"
    assert b"<script>" not in body
    rows = json.loads(body)["postings"]
    assert any(r["title"] == "Analyst <script>x</script>" for r in rows)


def test_description_loads_on_request(server):
    assert api(server, "description?uid=greenhouse:1") == {"description": "Build dashboards."}


@pytest.mark.parametrize("query", ["uid=greenhouse:99", "uid=", "", "uid=a&uid=b"])
def test_unknown_description_is_not_found(server, query):
    assert request(server, f"/{KEY}/api/description?{query}")[0].status == 404


def test_data_is_read_fresh_on_each_request(server, tmp_path):
    path = tmp_path / "decisions.csv"
    text = path.read_text(encoding="utf-8").replace("greenhouse:1,open,", "greenhouse:1,skipped,")
    path.write_text(text, encoding="utf-8")
    rows = {r["uid"]: r for r in api(server, "postings")["postings"]}
    assert rows["greenhouse:1"]["action"] == "skipped"


def test_posting_missing_from_the_store_still_shows(tmp_path):
    Decisions.load(tmp_path / "decisions.csv").append([posting(7)], "2026-12-07")
    srv = make_server(tmp_path, port=0, key=KEY)
    thread = threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        row = api(srv, "postings")["postings"][0]
    finally:
        srv.shutdown()
        srv.server_close()
    assert row["uid"] == "greenhouse:7"
    assert row["title"] == "Data Analyst"
    assert row["pay"] == ""
    assert row["in_store"] is False


def test_problems_in_the_decisions_file_are_reported(server, tmp_path):
    with (tmp_path / "decisions.csv").open("a", encoding="utf-8") as f:
        f.write("greenhouse:9,skiped,,,,,,,\n")
    data = api(server, "postings")
    assert any("skiped" in p for p in data["problems"])


def test_unreadable_decisions_file_is_an_error_not_a_crash(server, tmp_path):
    (tmp_path / "decisions.csv").write_text("title\nx\n", encoding="utf-8")
    response, body = request(server, f"/{KEY}/api/postings")
    assert response.status == 500
    assert "decisions.csv" in json.loads(body)["error"]


# Changing an action


def origin(server):
    return f"http://127.0.0.1:{server.server_address[1]}"


def post_action(server, uids=("greenhouse:1",), action="skipped", version=None, **overrides):
    payload = {"uids": list(uids), "action": action}
    payload["version"] = api(server, "postings")["version"] if version is None else version
    headers = {"Origin": origin(server), "Content-Type": "application/json"}
    headers |= overrides.pop("headers", {})
    body = overrides.pop("body", json.dumps(payload).encode("utf-8"))
    return request(server, f"/{KEY}/api/action", method="POST", headers=headers, body=body)


def test_postings_come_with_a_version(server, tmp_path):
    version = api(server, "postings")["version"]
    assert version == Decisions.load(tmp_path / "decisions.csv").version


def test_action_is_saved(server, tmp_path):
    response, body = post_action(server)
    assert response.status == 200
    decisions = Decisions.load(tmp_path / "decisions.csv")
    assert decisions.action("greenhouse:1") == "skipped"
    assert json.loads(body) == {
        "uids": ["greenhouse:1"],
        "action": "skipped",
        "version": decisions.version,
        "updated": date.today().isoformat(),
    }
    rows = {r["uid"]: r for r in api(server, "postings")["postings"]}
    assert rows["greenhouse:1"]["action"] == "skipped"


def test_action_change_records_the_date(server, tmp_path):
    post_action(server)
    today = date.today().isoformat()
    assert Decisions.load(tmp_path / "decisions.csv").row("greenhouse:1")["updated"] == today
    rows = {r["uid"]: r for r in api(server, "postings")["postings"]}
    assert rows["greenhouse:1"]["updated"] == today
    assert rows["greenhouse:2"]["updated"] == ""


def test_saving_to_an_older_file_adds_the_updated_column(server, tmp_path):
    path = tmp_path / "decisions.csv"
    old = (
        path.read_text(encoding="utf-8")
        .replace("shown,updated,", "shown,")
        .replace("2026-12-06,,", "2026-12-06,")
    )
    path.write_text(old, encoding="utf-8", newline="")
    assert not Decisions.load(path).has_columns("updated")
    response, _ = post_action(server)
    assert response.status == 200
    row = Decisions.load(path).row("greenhouse:1")
    assert (row["action"], row["updated"]) == ("skipped", date.today().isoformat())


@pytest.mark.parametrize(
    ("uids", "action"), [(["greenhouse:9"], "skipped"), (["greenhouse:1"], "nope")]
)
def test_refused_save_leaves_an_older_file_alone(server, tmp_path, uids, action):
    path = tmp_path / "decisions.csv"
    old = (
        path.read_text(encoding="utf-8")
        .replace("shown,updated,", "shown,")
        .replace("2026-12-06,,", "2026-12-06,")
    )
    path.write_text(old, encoding="utf-8", newline="")
    response, _ = post_action(server, uids=uids, action=action)
    assert response.status in (400, 404)
    assert path.read_text(encoding="utf-8") == old


def test_stale_page_cannot_overwrite_a_change_on_disk(server, tmp_path):
    version = api(server, "postings")["version"]
    Decisions.load(tmp_path / "decisions.csv").set_action("greenhouse:1", "have applied")
    response, body = post_action(server, action="skipped", version=version)
    assert response.status == 409
    assert "reload" in json.loads(body)["error"].lower()
    assert Decisions.load(tmp_path / "decisions.csv").action("greenhouse:1") == "have applied"


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({"headers": {"Origin": "https://evil.example"}}, 403),
        ({"headers": {"Origin": "null"}}, 403),
        ({"headers": {"Content-Type": "text/plain"}}, 415),
        ({"headers": {"Content-Type": "application/x-www-form-urlencoded"}}, 415),
        ({"body": b"{not json"}, 400),
        ({"body": b"[]"}, 400),
        ({"body": json.dumps({"uids": ["greenhouse:1"], "action": "skipped"}).encode()}, 400),
        ({"body": b'{"uid": "greenhouse:1", "action": "skipped", "version": ""}'}, 400),
    ],
)
def test_bad_requests_change_nothing(server, tmp_path, overrides, status):
    before = (tmp_path / "decisions.csv").read_bytes()
    assert post_action(server, **overrides)[0].status == status
    assert (tmp_path / "decisions.csv").read_bytes() == before


def test_too_large_body_is_refused_before_reading_it(server, tmp_path):
    before = (tmp_path / "decisions.csv").read_bytes()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest("POST", f"/{KEY}/api/action", skip_host=True)
    for name, value in (
        ("Host", f"127.0.0.1:{server.server_address[1]}"),
        ("Origin", origin(server)),
        ("Content-Type", "application/json"),
        ("Content-Length", str(viewer.MAX_BODY + 1)),
    ):
        conn.putheader(name, value)
    conn.endheaders()
    response = conn.getresponse()
    conn.close()
    assert response.status == 413
    assert (tmp_path / "decisions.csv").read_bytes() == before


def test_missing_origin_is_refused(server, tmp_path):
    before = (tmp_path / "decisions.csv").read_bytes()
    version = api(server, "postings")["version"]
    body = json.dumps({"uids": ["greenhouse:1"], "action": "skipped", "version": version})
    headers = {"Content-Type": "application/json"}
    response, _ = request(server, f"/{KEY}/api/action", "POST", headers=headers, body=body)
    assert response.status == 403
    assert (tmp_path / "decisions.csv").read_bytes() == before


def test_wrong_host_or_key_is_refused(server, tmp_path):
    before = (tmp_path / "decisions.csv").read_bytes()
    headers = {"Origin": origin(server), "Content-Type": "application/json"}
    body = b"{}"
    assert request(server, "/nope/api/action", "POST", headers=headers, body=body)[0].status == 404
    response, _ = request(
        server, f"/{KEY}/api/action", "POST", host="evil.example", headers=headers, body=body
    )
    assert response.status == 403
    assert (tmp_path / "decisions.csv").read_bytes() == before


@pytest.mark.parametrize(
    ("uids", "action", "status"),
    [
        (["greenhouse:99"], "skipped", 404),
        (["greenhouse:1", "greenhouse:99"], "skipped", 404),
        (["greenhouse:1"], "maybe", 400),
        (["greenhouse:1"], 7, 400),
        ([], "skipped", 400),
        (["greenhouse:1", 2], "skipped", 400),
        ("greenhouse:1", "skipped", 400),
    ],
)
def test_unknown_posting_or_action_is_refused(server, tmp_path, uids, action, status):
    before = (tmp_path / "decisions.csv").read_bytes()
    body = {"uids": uids, "action": action, "version": api(server, "postings")["version"]}
    assert post_action(server, body=json.dumps(body).encode())[0].status == status
    assert (tmp_path / "decisions.csv").read_bytes() == before


def test_localhost_origin_is_accepted(server):
    port = server.server_address[1]
    headers = {"Origin": f"http://localhost:{port}"}
    response, _ = post_action(server, headers=headers)
    assert response.status == 200


def test_postings_api_lists_the_actions_in_order(server):
    assert api(server, "postings")["actions"] == list(ACTIONS)


def test_in_progress_is_every_action_still_being_worked():
    assert IN_PROGRESS == ("review me", "reviewed", "will apply", "have applied", "interviewing")


def test_postings_api_lists_the_in_progress_actions(server):
    assert api(server, "postings")["in_progress"] == list(IN_PROGRESS)


def _web(name: str) -> str:
    return (Path(viewer.__file__).parent / "web" / name).read_text(encoding="utf-8")


def test_newest_posted_is_the_default_sort():
    assert '<option value="posted" selected>newest posted</option>' in _web("index.html")
    assert 'sort: "posted",' in _web("app.js")


def test_action_filter_offers_in_progress():
    js = _web("app.js")
    assert 'option(IN_PROGRESS_FILTER, "in progress")' in js
    assert "state.inProgress.has(row.action)" in js


def test_marking_skipped_closes_the_full_description():
    js = _web("app.js")
    assert 'if (wanted === "skipped") closeDescription(body, toggle);' in js


def test_quick_buttons_and_the_actions_they_work_from():
    js = _web("app.js")
    assert '{ action: "skipped", from: ["open", "review me", "skipped", "reviewed"] },' in js
    assert '{ action: "review me", from: ["open", "review me", "skipped"] },' in js
    assert '{ action: "will apply", from: ["open", "reviewed"] },' in js


def test_any_quick_button_closes_the_full_description():
    js = _web("app.js")
    hook = "const quick = quickButtons(row, (action) => {\n    closeDescription(body, toggle);"
    assert hook in js


def test_several_postings_change_in_one_save(server, tmp_path):
    before = (tmp_path / "decisions.csv").read_text(encoding="utf-8")
    uids = ["greenhouse:3", "greenhouse:1", "greenhouse:3"]
    response, body = post_action(server, uids=uids, action="review me")
    assert response.status == 200
    assert json.loads(body)["uids"] == ["greenhouse:3", "greenhouse:1"]
    decisions = Decisions.load(tmp_path / "decisions.csv")
    assert [decisions.action(f"greenhouse:{n}") for n in (1, 2, 3)] == [
        "review me",
        "open",
        "review me",
    ]
    after = (tmp_path / "decisions.csv").read_text(encoding="utf-8")
    assert len(after.splitlines()) == len(before.splitlines())


def test_a_large_selection_fits_in_one_request(server):
    uids = ["greenhouse:1"] * 5000
    assert post_action(server, uids=uids, action="skipped")[0].status == 200


# Get jobs and Review jobs


class FakeRunner:
    def __init__(self, code=0, output="## jobscouter run\n\n- New matches: 2\n"):
        self.calls = []
        self.release = threading.Event()
        self.release.set()
        self.code, self.output = code, output

    def __call__(self, home, kind, progress):
        self.calls.append((home, kind))
        progress("board 1 of 2")
        self.release.wait(5)
        return self.code, self.output


@pytest.fixture
def runner(server):
    fake = FakeRunner()
    server.runner = fake
    return fake


def post_job(server, kind="run", **overrides):
    headers = {"Origin": origin(server), "Content-Type": "application/json"}
    headers |= overrides.pop("headers", {})
    body = overrides.pop("body", json.dumps({"kind": kind}).encode("utf-8"))
    return request(server, f"/{KEY}/api/job", method="POST", headers=headers, body=body)


def wait_for_job(server):
    for _ in range(200):
        job = api(server, "job")
        if not job["running"]:
            return job
        threading.Event().wait(0.01)
    raise AssertionError("job never finished")


def test_no_job_yet(server, runner):
    assert api(server, "job") == {
        "kind": None,
        "running": False,
        "code": None,
        "output": "",
        "progress": "",
        "seconds": 0,
    }


@pytest.mark.parametrize("kind", ["run", "review"])
def test_job_runs_and_reports(server, runner, tmp_path, kind):
    response, body = post_job(server, kind)
    assert response.status == 202
    job = wait_for_job(server)
    seconds = job.pop("seconds")
    assert job == {
        "kind": kind,
        "running": False,
        "code": 0,
        "output": runner.output,
        "progress": "",
    }
    assert isinstance(seconds, int) and seconds >= 0
    assert runner.calls == [(tmp_path, kind)]


def test_a_running_job_shows_its_progress(server, runner):
    runner.release.clear()
    post_job(server, "run")
    for _ in range(200):
        job = api(server, "job")
        if job["progress"]:
            break
        threading.Event().wait(0.01)
    assert job["running"] is True
    assert job["progress"] == "board 1 of 2"
    assert job["seconds"] >= 0
    runner.release.set()
    wait_for_job(server)


def test_only_one_job_at_a_time(server, runner):
    runner.release.clear()
    assert post_job(server, "run")[0].status == 202
    response, body = post_job(server, "review")
    assert response.status == 409
    assert "already running" in json.loads(body)["error"]
    assert api(server, "job")["running"] is True
    runner.release.set()
    wait_for_job(server)
    assert [kind for _, kind in runner.calls] == ["run"]
    assert post_job(server, "review")[0].status == 202
    wait_for_job(server)


def test_actions_wait_while_a_job_runs(server, runner, tmp_path):
    before = (tmp_path / "decisions.csv").read_bytes()
    runner.release.clear()
    post_job(server, "review")
    response, body = post_action(server)
    assert response.status == 409
    assert "job" in json.loads(body)["error"]
    assert (tmp_path / "decisions.csv").read_bytes() == before
    runner.release.set()
    wait_for_job(server)
    assert post_action(server)[0].status == 200


def test_a_failing_job_reports_its_code(server, runner):
    runner.code, runner.output = 1, "error: every board failed; nothing changed\n"
    post_job(server)
    assert wait_for_job(server)["code"] == 1


def test_a_job_that_cannot_start_is_reported(server):
    def broken(home, kind, progress):
        raise OSError("no python")

    server.runner = broken
    post_job(server)
    job = wait_for_job(server)
    assert job["code"] == -1
    assert "no python" in job["output"]


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({"headers": {"Origin": "https://evil.example"}}, 403),
        ({"headers": {"Content-Type": "text/plain"}}, 415),
        ({"body": b'{"kind": "init"}'}, 400),
        ({"body": b'{"kind": ["run"]}'}, 400),
        ({"body": b"run"}, 400),
    ],
)
def test_bad_job_requests_start_nothing(server, runner, overrides, status):
    assert post_job(server, **overrides)[0].status == status
    assert runner.calls == []


def test_job_needs_the_key_and_host(server, runner):
    headers = {"Origin": origin(server), "Content-Type": "application/json"}
    body = b'{"kind": "run"}'
    assert request(server, "/nope/api/job", "POST", headers=headers, body=body)[0].status == 404
    response, _ = request(
        server, f"/{KEY}/api/job", "POST", host="evil.example", headers=headers, body=body
    )
    assert response.status == 403
    assert runner.calls == []


def test_job_command_is_the_cli(tmp_path):
    assert viewer.job_command(tmp_path, "review") == [
        sys.executable,
        "-m",
        "jobscouter",
        "review",
        "--home",
        str(tmp_path.resolve()),
    ]


def test_get_jobs_asks_for_progress(tmp_path):
    assert viewer.job_command(tmp_path, "run")[-3:] == [
        "--home",
        str(tmp_path.resolve()),
        "--progress",
    ]


def test_progress_lines_are_passed_on_not_kept(tmp_path):
    script = (
        "import sys\n"
        "print('progress: board 1 of 2', file=sys.stderr, flush=True)\n"
        "print('WARNING slow board', file=sys.stderr, flush=True)\n"
        "print('progress: board 2 of 2', file=sys.stderr, flush=True)\n"
        "print('## report')\n"
        "sys.exit(3)\n"
    )
    seen = []
    code, output = viewer.run_command([sys.executable, "-c", script], seen.append)
    assert code == 3
    assert seen == ["board 1 of 2", "board 2 of 2"]
    assert output == "## report\nWARNING slow board\n"


def test_default_runner_runs_the_real_command(tmp_path):
    (tmp_path / "config").mkdir()
    for name in ("filters.yml", "watchlist.yml"):
        (tmp_path / "config" / name).write_bytes((REPO_CONFIG / name).read_bytes())
    code, output = viewer.run_job(tmp_path, "review", lambda text: None)
    assert code == 0
    assert "- Marked 'review me': 0" in output
    assert "\r" not in output


# Notes


def post_note(server, uid="greenhouse:1", notes="Ask about travel.", version=None, **overrides):
    payload = {"uid": uid, "notes": notes}
    payload["version"] = api(server, "postings")["version"] if version is None else version
    headers = {"Origin": origin(server), "Content-Type": "application/json"}
    headers |= overrides.pop("headers", {})
    body = json.dumps(payload).encode("utf-8")
    return request(server, f"/{KEY}/api/notes", method="POST", headers=headers, body=body)


def test_note_is_saved_and_shown(server, tmp_path):
    response, body = post_note(server, notes="Ask about travel.\r\nAnd the 401k.")
    assert response.status == 200
    decisions = Decisions.load(tmp_path / "decisions.csv")
    row = decisions.row("greenhouse:1")
    assert row["notes"] == "Ask about travel.\nAnd the 401k."
    assert (row["action"], row["updated"]) == ("open", "")
    assert json.loads(body) == {
        "uid": "greenhouse:1",
        "notes": "Ask about travel.\nAnd the 401k.",
        "version": decisions.version,
    }
    rows = {r["uid"]: r for r in api(server, "postings")["postings"]}
    assert rows["greenhouse:1"]["notes"] == "Ask about travel.\nAnd the 401k."
    assert rows["greenhouse:2"]["notes"] == ""


def test_note_can_be_cleared(server, tmp_path):
    post_note(server)
    assert post_note(server, notes="")[0].status == 200
    assert Decisions.load(tmp_path / "decisions.csv").row("greenhouse:1")["notes"] == ""


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({"uid": "greenhouse:9"}, 404),
        ({"notes": "x" * (viewer.MAX_NOTE_LENGTH + 1)}, 400),
        ({"notes": "bell\x07"}, 400),
        ({"notes": 123}, 400),
        ({"version": "stale"}, 409),
        ({"headers": {"Origin": "http://evil.example"}}, 403),
    ],
)
def test_bad_note_saves_change_nothing(server, tmp_path, overrides, status):
    before = (tmp_path / "decisions.csv").read_bytes()
    assert post_note(server, **overrides)[0].status == status
    assert (tmp_path / "decisions.csv").read_bytes() == before


def test_notes_wait_while_a_job_runs(server, runner, tmp_path):
    before = (tmp_path / "decisions.csv").read_bytes()
    runner.release.clear()
    post_job(server, "review")
    assert post_note(server)[0].status == 409
    assert (tmp_path / "decisions.csv").read_bytes() == before
    runner.release.set()
    wait_for_job(server)


def test_note_saved_to_a_file_without_a_notes_column(server, tmp_path):
    path = tmp_path / "decisions.csv"
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([r[:-1] for r in rows])
    path.write_text(out.getvalue(), encoding="utf-8", newline="")
    assert not Decisions.load(path).has_columns("notes")
    assert post_note(server)[0].status == 200
    assert Decisions.load(path).row("greenhouse:1")["notes"] == "Ask about travel."


# Search


def search(server, query):
    return api(server, f"search?q={quote(query)}")["uids"]


def test_search_finds_words_in_the_description(server):
    assert search(server, "boston") == ["greenhouse:2"]


def test_search_needs_every_word(server):
    assert search(server, "relocate dashboards") == []
    assert search(server, "RELOCATE  boston") == ["greenhouse:2"]


def test_search_covers_title_company_and_location(server):
    assert search(server, "script") == ["greenhouse:2"]
    assert search(server, "london") == ["greenhouse:3"]
    assert len(search(server, "example co")) == 3


def test_search_covers_notes_and_ai_reason(server, tmp_path):
    post_note(server, notes="Ask about travel.")
    decisions = Decisions.load(tmp_path / "decisions.csv")
    decisions.update({"greenhouse:3": {"ai_reason": "Office in Reading."}})
    assert search(server, "travel") == ["greenhouse:1"]
    assert search(server, "reading") == ["greenhouse:3"]


def test_search_covers_ai_gaps(server, tmp_path):
    decisions = Decisions.load(tmp_path / "decisions.csv")
    decisions.update({"greenhouse:2": {"ai_gaps": "AWS required; LWC"}})
    assert search(server, "lwc") == ["greenhouse:2"]


def test_rows_carry_ai_gaps_as_a_list(server, tmp_path):
    decisions = Decisions.load(tmp_path / "decisions.csv")
    decisions.update({"greenhouse:2": {"ai_gaps": "AWS required; LWC"}})
    rows = {r["uid"]: r for r in api(server, "postings")["postings"]}
    assert rows["greenhouse:2"]["ai_gaps"] == ["AWS required", "LWC"]
    assert rows["greenhouse:1"]["ai_gaps"] == []


def test_rows_without_a_gaps_column_have_no_gaps(tmp_path):
    path = tmp_path / "decisions.csv"
    path.write_text("uid,action\ngreenhouse:1,open\n", encoding="utf-8")
    assert viewer.postings_payload(tmp_path)["postings"][0]["ai_gaps"] == []


def test_gaps_show_above_the_reason():
    js = _web("app.js")
    assert "wide(gapsLine(row.ai_gaps), row.ai_reason)" in js
    assert 'el("span", "badge gap", gap)' in js


def test_has_gaps_filter():
    assert '<input id="gaps-filter" type="checkbox">' in _web("index.html")
    js = _web("app.js")
    assert "if (state.hasGaps && row.ai_gaps.length === 0) return false;" in js
    assert 'row.ai_gaps.join(" ")' in js


def test_empty_search_matches_every_row(server):
    assert len(search(server, "  ")) == 3


def test_search_finds_a_posting_missing_from_the_store(tmp_path):
    Decisions.load(tmp_path / "decisions.csv").append([posting(7)], "2026-12-07")
    assert viewer.search(tmp_path, "analyst") == ["greenhouse:7"]
    assert viewer.search(tmp_path, "dashboards") == []


@pytest.mark.parametrize(
    "query",
    [
        f"q={'x' * (viewer.MAX_QUERY_LENGTH + 1)}",
        "q=" + "+".join(["a"] * (viewer.MAX_QUERY_WORDS + 1)),
        "",
        "q=a&q=b",
    ],
)
def test_bad_searches_are_refused(server, query):
    assert request(server, f"/{KEY}/api/search?{query}")[0].status == 400
