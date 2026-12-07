"""Minimal GitHub REST client for the digest Issue. Uses the built-in GITHUB_TOKEN."""

import os
import re
from collections.abc import Mapping
from typing import Any

import requests

from jobscouter.digest import DIGEST_MARKER, TITLE_PREFIX

API_ROOT = "https://api.github.com"
API_VERSION = "2026-03-10"
TIMEOUT_SECONDS = 30
_REPO = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")
_MESSAGE_LIMIT = 200


class GitHubError(Exception):
    """Raised when a GitHub API call fails. Never contains the token."""


class GitHub:
    def __init__(self, repo: str, token: str, session: requests.Session | None = None) -> None:
        if not isinstance(repo, str) or not _REPO.fullmatch(repo) or ".." in repo:
            raise GitHubError("GITHUB_REPOSITORY must look like owner/repo")
        if not token:
            raise GitHubError("GITHUB_TOKEN is empty")
        self.repo = repo
        self._token = token
        self._http = session or requests.Session()

    def __repr__(self) -> str:
        return f"GitHub(repo={self.repo!r})"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "GitHub":
        repo = env.get("GITHUB_REPOSITORY", "")
        token = env.get("GITHUB_TOKEN", "")
        if not repo:
            raise GitHubError("GITHUB_REPOSITORY is not set")
        if not token:
            raise GitHubError("GITHUB_TOKEN is not set")
        return cls(repo, token)

    @property
    def owner(self) -> str:
        return self.repo.split("/", 1)[0]

    def get_repo(self) -> dict[str, Any]:
        data = self._request("GET", f"{API_ROOT}/repos/{self.repo}").json()
        if not isinstance(data, dict):
            raise GitHubError("GET repo: unexpected response shape")
        return data

    def list_digest_issues(self, state: str, since: str | None = None) -> list[dict[str, Any]]:
        params = {"state": state, "per_page": "100"}
        if since:
            params["since"] = since
        url: str | None = f"{API_ROOT}/repos/{self.repo}/issues"
        found: list[dict[str, Any]] = []
        while url:
            resp = self._request("GET", url, params=params)
            items = resp.json()
            if not isinstance(items, list):
                raise GitHubError("GET issues: unexpected response shape")
            found += [i for i in items if isinstance(i, dict) and _is_digest(i)]
            url = resp.links.get("next", {}).get("url")
            params = None
            if url and not url.startswith(f"{API_ROOT}/"):
                raise GitHubError("GET issues: unexpected pagination URL; refusing to follow")
        return found

    def create_issue(self, title: str, body: str) -> int:
        url = f"{API_ROOT}/repos/{self.repo}/issues"
        payload = {"title": title, "body": body, "assignees": [self.owner]}
        try:
            resp = self._request("POST", url, json=payload)
        except _Unprocessable:
            payload.pop("assignees")
            resp = self._request("POST", url, json=payload)
        number = resp.json().get("number")
        if not isinstance(number, int):
            raise GitHubError("POST issues: response has no issue number")
        return number

    def close_issue(self, number: int) -> None:
        url = f"{API_ROOT}/repos/{self.repo}/issues/{int(number)}"
        self._request("PATCH", url, json={"state": "closed", "state_reason": "completed"})

    def _request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "jobscouter",
        }
        where = f"{method} {url.removeprefix(API_ROOT).split('?')[0]}"
        try:
            resp = self._http.request(
                method, url, headers=headers, timeout=TIMEOUT_SECONDS, **kwargs
            )
        except requests.RequestException as exc:
            raise GitHubError(f"{where}: request failed ({type(exc).__name__})") from None
        if resp.status_code == 422 and method == "POST":
            raise _Unprocessable(self._describe(where, resp))
        if not resp.ok:
            raise GitHubError(self._describe(where, resp))
        return resp

    def _describe(self, where: str, resp: requests.Response) -> str:
        try:
            message = str(resp.json().get("message", ""))
        except (ValueError, AttributeError):
            message = ""
        message = message.replace(self._token, "***")[:_MESSAGE_LIMIT]
        return f"{where}: HTTP {resp.status_code}" + (f" ({message})" if message else "")


class _Unprocessable(GitHubError):
    pass


def _is_digest(item: dict[str, Any]) -> bool:
    if "pull_request" in item:
        return False
    title = item.get("title") or ""
    body = item.get("body") or ""
    return isinstance(title, str) and title.startswith(TITLE_PREFIX) and DIGEST_MARKER in body
