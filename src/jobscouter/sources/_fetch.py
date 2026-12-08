"""Shared HTTP and field helpers for job board sources."""

import math
import re
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import requests

from jobscouter.config import SLUG_PATTERN
from jobscouter.sources import BoardNotFound, SourceError

TIMEOUT_SECONDS = 30
HEADERS = {"User-Agent": "jobscouter", "Accept": "application/json"}
# Seconds to wait before each retry of a passing error.
RETRY_WAITS = (2, 6)
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
sleep = time.sleep


def _passing(exc: requests.RequestException) -> bool:
    return isinstance(exc, requests.ConnectionError) and not isinstance(exc, requests.Timeout)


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
    return request_json(
        source, board, url, params=params, session=session, not_found_hint=not_found_hint
    )


def request_json(
    source: str,
    board: str,
    url: str,
    *,
    params: Mapping[str, str] | None = None,
    body: Mapping[str, Any] | None = None,
    session: requests.Session | None = None,
    not_found_hint: str = "check the slug in watchlist.yml",
    not_found: frozenset[int] = frozenset({404}),
) -> Any:
    # GET, or POST when body is given; retries passing errors (ADR 0006).
    http = session or requests.Session()
    for wait in (*RETRY_WAITS, None):
        try:
            if body is None:
                resp = http.get(url, params=params, timeout=TIMEOUT_SECONDS, headers=HEADERS)
            else:
                resp = http.post(url, json=body, timeout=TIMEOUT_SECONDS, headers=HEADERS)
        except requests.RequestException as exc:
            if wait is None or not _passing(exc):
                raise SourceError(
                    f"{source} board {board!r}: request failed ({type(exc).__name__})"
                ) from exc
        else:
            if wait is None or resp.status_code not in RETRY_STATUSES:
                break
        sleep(wait)
    if resp.status_code in not_found:
        raise BoardNotFound(f"{source} board {board!r} not found; {not_found_hint}")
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


def utc_date(value: Any) -> str:
    # ISO 8601 timestamp to a UTC YYYY-MM-DD date; "" when missing or unreadable.
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return ""
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC)
    return parsed.date().isoformat()


def epoch_ms_date(value: Any) -> str:
    # Milliseconds since 1970 to a UTC YYYY-MM-DD date; "" when missing or unreadable.
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return ""
    try:
        return datetime.fromtimestamp(value / 1000, tz=UTC).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def amount(value: Any) -> float | None:
    # A finite, non-boolean number or None; raises for anything else.
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"pay amount must be a number, got {type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError("pay amount must be finite")
    return value
