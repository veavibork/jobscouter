"""Greenhouse job board source."""

import html
import logging
import re
from typing import Any

import requests

from jobscouter.config import SLUG_PATTERN
from jobscouter.posting import Pay, PayInterval, Posting
from jobscouter.sources import SourceError
from jobscouter.sources._html import html_to_text

SOURCE = "greenhouse"
API_URL = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
BOARD_PAGE = "https://job-boards.greenhouse.io/{board}"
PARAMS = {"content": "true", "pay_transparency": "true"}
TIMEOUT_SECONDS = 30
HOURLY_GUESS_BELOW = 1000

_INTERVAL_WORDS = [
    (PayInterval.HOUR, re.compile(r"\b(hour|hourly|per hour)\b", re.I)),
    (PayInterval.DAY, re.compile(r"\b(day|daily|per diem)\b", re.I)),
    (PayInterval.WEEK, re.compile(r"\b(week|weekly)\b", re.I)),
    (PayInterval.MONTH, re.compile(r"\b(month|monthly)\b", re.I)),
    (PayInterval.YEAR, re.compile(r"\b(year|yearly|annual|annually|salary)\b", re.I)),
]
_REMOTE_VALUES = {"remote"}
_NOT_REMOTE_VALUES = {"hybrid", "on-site", "onsite", "in office", "in-office", "office"}

log = logging.getLogger(__name__)


def fetch(token: str, session: requests.Session | None = None) -> list[Posting]:
    if not isinstance(token, str) or not re.fullmatch(SLUG_PATTERN, token):
        raise SourceError(f"{SOURCE}: invalid board token {token!r}")
    http = session or requests.Session()
    try:
        resp = http.get(
            API_URL.format(board=token),
            params=PARAMS,
            timeout=TIMEOUT_SECONDS,
            headers={"User-Agent": "jobscouter", "Accept": "application/json"},
        )
    except requests.RequestException as exc:
        raise SourceError(
            f"{SOURCE} board {token!r}: request failed ({type(exc).__name__})"
        ) from exc
    if resp.status_code == 404:
        raise SourceError(f"{SOURCE} board {token!r} not found; check the slug in watchlist.yml")
    if not resp.ok:
        raise SourceError(f"{SOURCE} board {token!r}: HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise SourceError(f"{SOURCE} board {token!r}: response is not valid JSON") from exc
    return parse(data, token)


def parse(data: Any, token: str) -> list[Posting]:
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise SourceError(f"{SOURCE} board {token!r}: unexpected response shape")
    postings = []
    for job in data["jobs"]:
        try:
            postings.append(_to_posting(job, token))
        except (ValueError, TypeError) as exc:
            job_id = repr(job.get("id") if isinstance(job, dict) else None)[:40]
            log.warning("%s %s: skipped posting %s: %s", SOURCE, token, job_id, exc)
    return postings


def interval_from_title(title: str, amount: float) -> tuple[PayInterval, bool]:
    for interval, pattern in _INTERVAL_WORDS:
        if pattern.search(title or ""):
            return interval, False
    guess = PayInterval.HOUR if amount < HOURLY_GUESS_BELOW else PayInterval.YEAR
    return guess, True


def _to_posting(job: Any, token: str) -> Posting:
    if not isinstance(job, dict):
        raise TypeError("job is not an object")
    job_id = job.get("id")
    if isinstance(job_id, bool) or not isinstance(job_id, int | str) or not str(job_id).strip():
        raise ValueError("missing or invalid id")
    location = job.get("location") if isinstance(job.get("location"), dict) else {}
    location_name = _text(location.get("name"))
    return Posting(
        source=SOURCE,
        source_id=str(job_id),
        company=_text(job.get("company_name")) or token,
        title=_require_text(job, "title"),
        url=_require_text(job, "absolute_url"),
        location=location_name,
        remote=_remote(location_name, job.get("metadata")),
        description=html_to_text(html.unescape(_text(job.get("content")))),
        pay=_pay_ranges(job.get("pay_input_ranges"), token, job_id),
        company_url=BOARD_PAGE.format(board=token),
    )


def _pay_ranges(raw: Any, token: str, job_id: Any) -> tuple[Pay, ...]:
    if not isinstance(raw, list):
        return ()
    seen: dict[tuple, Pay] = {}
    for item in raw:
        try:
            pay = _to_pay(item)
        except (ValueError, TypeError) as exc:
            shown = repr(job_id)[:40]
            log.warning("%s %s: skipped pay range on posting %s: %s", SOURCE, token, shown, exc)
            continue
        key = (pay.min, pay.max, pay.currency, pay.label)
        seen.setdefault(key, pay)
    return tuple(seen.values())


def _to_pay(item: Any) -> Pay:
    if not isinstance(item, dict):
        raise TypeError("pay range is not an object")
    low = _cents_to_units(item.get("min_cents"))
    high = _cents_to_units(item.get("max_cents"))
    label = _text(item.get("title"))
    amount = high if high is not None else low
    interval, guessed = interval_from_title(label, amount if amount is not None else 0)
    return Pay(
        min=low,
        max=high,
        currency=_text(item.get("currency_type")),
        interval=interval,
        label=label,
        interval_guessed=guessed,
    )


def _cents_to_units(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(
            f"pay amount must be an integer number of cents, got {type(value).__name__}"
        )
    return value / 100


def _remote(location_name: str, metadata: Any) -> bool | None:
    if "remote" in location_name.lower():
        return True
    for item in metadata if isinstance(metadata, list) else []:
        if not isinstance(item, dict) or _text(item.get("name")).lower() != "workplace type":
            continue
        value = _text(item.get("value")).lower()
        if value in _REMOTE_VALUES:
            return True
        if value in _NOT_REMOTE_VALUES:
            return False
    return None


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _require_text(job: dict, key: str) -> str:
    value = _text(job.get(key))
    if not value:
        raise ValueError(f"missing {key}")
    return value
