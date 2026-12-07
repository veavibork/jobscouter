import copy
import json
from pathlib import Path

import pytest
import responses
from responses import matchers

from jobscouter.digest import DIGEST_MARKER
from jobscouter.github import API_ROOT, API_VERSION, GitHub, GitHubError

FIXTURE = Path(__file__).parent / "fixtures" / "github" / "issues_list.json"
REPO = "example-owner/private-jobs"
TOKEN = "ghs_FAKEtoken0000000000000000000000000000"  # noqa: S105
ISSUES_URL = f"{API_ROOT}/repos/{REPO}/issues"


@pytest.fixture
def real_items() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def digest_issue(real_items, number=10, body_extra="") -> dict:
    item = copy.deepcopy(real_items[0])
    item["number"] = number
    item["title"] = "jobscouter: 2 new (2026-12-06)"
    item["body"] = f"{DIGEST_MARKER}\nhello\n{body_extra}"
    return item


@pytest.fixture
def gh() -> GitHub:
    return GitHub(REPO, TOKEN)


def test_from_env_reads_repo_and_token():
    gh = GitHub.from_env({"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": TOKEN})
    assert gh.repo == REPO
    assert gh.owner == "example-owner"


@pytest.mark.parametrize(
    ("env", "missing"),
    [({"GITHUB_TOKEN": TOKEN}, "GITHUB_REPOSITORY"), ({"GITHUB_REPOSITORY": REPO}, "GITHUB_TOKEN")],
)
def test_from_env_names_what_is_missing(env, missing):
    with pytest.raises(GitHubError, match=missing):
        GitHub.from_env(env)


@pytest.mark.parametrize("repo", ["noslash", "a/b/c", "../x/y", "owner/re po", ""])
def test_bad_repo_is_rejected(repo):
    with pytest.raises(GitHubError, match="GITHUB_REPOSITORY"):
        GitHub(repo, TOKEN)


def test_token_never_in_repr(gh):
    assert TOKEN not in repr(gh)


@responses.activate
def test_list_sends_auth_and_version_headers(gh):
    responses.get(
        ISSUES_URL,
        json=[],
        match=[
            matchers.header_matcher(
                {"Authorization": f"Bearer {TOKEN}", "X-GitHub-Api-Version": API_VERSION}
            ),
            matchers.query_param_matcher({"state": "open", "per_page": "100"}),
        ],
    )
    assert gh.list_digest_issues("open") == []


@responses.activate
def test_list_keeps_only_digest_issues(gh, real_items):
    responses.get(ISSUES_URL, json=[*real_items, digest_issue(real_items)])
    found = gh.list_digest_issues("open")
    assert [i["number"] for i in found] == [10]


@responses.activate
def test_list_skips_pull_requests_even_with_marker(gh, real_items):
    pr = copy.deepcopy(real_items[1])
    pr["title"] = "jobscouter: 1 new (2026-12-06)"
    pr["body"] = DIGEST_MARKER
    responses.get(ISSUES_URL, json=[pr])
    assert gh.list_digest_issues("open") == []


@responses.activate
def test_list_follows_pagination(gh, real_items):
    page2 = f"{ISSUES_URL}?state=open&per_page=100&page=2"
    responses.get(
        ISSUES_URL,
        json=[digest_issue(real_items, 10)],
        headers={"Link": f'<{page2}>; rel="next"'},
        match=[matchers.query_param_matcher({"state": "open", "per_page": "100"})],
    )
    responses.get(page2, json=[digest_issue(real_items, 11)])
    assert [i["number"] for i in gh.list_digest_issues("open")] == [10, 11]


@responses.activate
def test_list_refuses_to_follow_pagination_off_github(gh, real_items):
    responses.get(
        ISSUES_URL,
        json=[digest_issue(real_items)],
        headers={"Link": '<https://evil.example/steal?page=2>; rel="next"'},
    )
    with pytest.raises(GitHubError, match="unexpected pagination URL"):
        gh.list_digest_issues("open")
    assert len(responses.calls) == 1


@responses.activate
def test_list_closed_passes_since(gh):
    responses.get(
        ISSUES_URL,
        json=[],
        match=[
            matchers.query_param_matcher(
                {"state": "closed", "per_page": "100", "since": "2026-11-23T00:00:00Z"}
            )
        ],
    )
    assert gh.list_digest_issues("closed", since="2026-11-23T00:00:00Z") == []


@responses.activate
def test_create_issue_assigns_owner(gh):
    responses.post(
        ISSUES_URL,
        json={"number": 12},
        status=201,
        match=[
            matchers.json_params_matcher(
                {"title": "t", "body": "b", "assignees": ["example-owner"]}
            )
        ],
    )
    assert gh.create_issue("t", "b") == 12


@responses.activate
def test_create_issue_retries_without_assignee_on_422(gh):
    responses.post(
        ISSUES_URL,
        json={"message": "Validation Failed"},
        status=422,
        match=[
            matchers.json_params_matcher(
                {"title": "t", "body": "b", "assignees": ["example-owner"]}
            )
        ],
    )
    responses.post(
        ISSUES_URL,
        json={"number": 13},
        status=201,
        match=[matchers.json_params_matcher({"title": "t", "body": "b"})],
    )
    assert gh.create_issue("t", "b") == 13


@responses.activate
def test_close_issue(gh):
    responses.patch(
        f"{ISSUES_URL}/10",
        json={"number": 10, "state": "closed"},
        match=[matchers.json_params_matcher({"state": "closed", "state_reason": "completed"})],
    )
    gh.close_issue(10)


@responses.activate
def test_http_error_is_clear_and_hides_token(gh):
    responses.get(ISSUES_URL, json={"message": f"Bad credentials {TOKEN}"}, status=401)
    with pytest.raises(GitHubError) as info:
        gh.list_digest_issues("open")
    text = str(info.value)
    assert "HTTP 401" in text
    assert TOKEN not in text


@responses.activate
def test_network_error_is_wrapped(gh):
    import requests

    responses.get(ISSUES_URL, body=requests.ConnectionError("down"))
    with pytest.raises(GitHubError, match="request failed"):
        gh.list_digest_issues("open")


@responses.activate
def test_get_repo(gh):
    responses.get(
        f"{API_ROOT}/repos/{REPO}", json={"private": True, "is_template": False, "name": "x"}
    )
    assert gh.get_repo()["private"] is True
