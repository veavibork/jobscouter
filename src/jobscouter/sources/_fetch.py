"""Shared HTTP and field helpers for job board sources."""

import re
from collections.abc import Mapping
from typing import Any

import requests

from jobscouter.config import SLUG_PATTERN
from jobscouter.sources import SourceError

TIMEOUT_SECONDS = 30
HEADERS = {"User-Agent": "jobscouter", "Accept": "application/json"}


def check_slug(source: str, board: str) -> None:
    if not isinstance(board, str) or not re.fullmatch(SLUG_PATTERN, board):
        raise SourceError(f"{source}: invalid board token {board!r}")


def get_json(
    source: str,
    board: str,
    url: str,
    params: Mapping[str, str],
    session: requests.Session | None = None,
    not_found_hint: str = "check the slug in watchlist.yml",
) -> Any:
    http = session or requests.Session()
    try:
        resp = http.get(url, params=params, timeout=TIMEOUT_SECONDS, headers=HEADERS)
    except requests.RequestException as exc:
        raise SourceError(
            f"{source} board {board!r}: request failed ({type(exc).__name__})"
        ) from exc
    if resp.status_code == 404:
        raise SourceError(f"{source} board {board!r} not found; {not_found_hint}")
    if not resp.ok:
        raise SourceError(f"{source} board {board!r}: HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise SourceError(f"{source} board {board!r}: response is not valid JSON") from exc


def text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def require_text(obj: dict, key: str) -> str:
    value = text(obj.get(key))
    if not value:
        raise ValueError(f"missing {key}")
    return value


def short_id(value: Any) -> str:
    # Caps untrusted ids before they reach a log line.
    return repr(value)[:40]
