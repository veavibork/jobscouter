"""Shared HTTP and field helpers for job board sources."""

import math
import re
import time
from collections.abc import Mapping, Sequence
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
# Longest Retry-After the run will wait out, in seconds.
MAX_RETRY_AFTER = 120
sleep = time.sleep
monotonic = time.monotonic


class RateLimited(SourceError):
    """Raised when a source still refuses with HTTP 429 after its retries."""


class Challenged(RateLimited):
    """Raised when a bot check (a Cloudflare challenge) answers instead of the source."""


class Pacer:
    # Keeps at least `seconds` between the starts of requests that share it.
    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self._last: float | None = None

    def wait(self) -> None:
        if self._last is not None:
            gap = self.seconds - (monotonic() - self._last)
            if gap > 0:
                sleep(gap)
        self._last = monotonic()


def _passing(exc: requests.RequestException) -> bool:
    return isinstance(exc, requests.ConnectionError) and not isinstance(exc, requests.Timeout)


def _retry_after(resp: requests.Response, default: float) -> float | None:
    # Seconds to wait from Retry-After; None when it asks for more than MAX_RETRY_AFTER.
    value = resp.headers.get("Retry-After", "")
    if not value.isdigit():
        return default
    seconds = int(value)
    return seconds if seconds <= MAX_RETRY_AFTER else None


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
    waits: Sequence[float] = RETRY_WAITS,
    pacer: Pacer | None = None,
    user_agent: str | None = None,
) -> Any:
    # GET, or POST when body is given; retries passing errors (ADR 0006).
    http = session or requests.Session()
    headers = HEADERS | {"User-Agent": user_agent} if user_agent else HEADERS
    for wait in (*waits, None):
        if pacer is not None:
            pacer.wait()
        try:
            if body is None:
                resp = http.get(url, params=params, timeout=TIMEOUT_SECONDS, headers=headers)
            else:
                resp = http.post(url, json=body, timeout=TIMEOUT_SECONDS, headers=headers)
        except requests.RequestException as exc:
            if wait is None or not _passing(exc):
                raise SourceError(
                    f"{source} board {board!r}: request failed ({type(exc).__name__})"
                ) from exc
        else:
            if resp.headers.get("Cf-Mitigated", "").lower() == "challenge":
                raise Challenged(
                    f"{source} board {board!r}: blocked by a bot check "
                    f"(Cloudflare challenge, HTTP {resp.status_code})"
                )
            if wait is None or resp.status_code not in RETRY_STATUSES:
                break
            if resp.status_code == 429:
                wait = _retry_after(resp, wait)
                if wait is None:
                    break
        sleep(wait)
    if resp.status_code == 429:
        raise RateLimited(f"{source} board {board!r}: rate limited (HTTP 429)")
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
