"""Greenhouse job board source."""

import html
import logging
import re
from typing import Any

import requests

from jobscouter.formatting import plain_line
from jobscouter.posting import Pay, PayInterval, Posting
from jobscouter.sources import SourceError
from jobscouter.sources._fetch import (
    check_slug,
    get_json,
    require_text,
    short_id,
    text,
    utc_date,
)
from jobscouter.sources._html import html_to_text

SOURCE = "greenhouse"
API_URL = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
BOARD_URL = "https://boards-api.greenhouse.io/v1/boards/{board}"
BOARD_PAGE = "https://job-boards.greenhouse.io/{board}"
PARAMS = {"content": "true", "pay_transparency": "true"}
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
    check_slug(SOURCE, token)
    data = get_json(SOURCE, token, API_URL.format(board=token), PARAMS, session)
    return parse(data, token)


def board_name(token: str, session: requests.Session | None = None) -> str:
    check_slug(SOURCE, token)
    try:
        data = get_json(SOURCE, token, BOARD_URL.format(board=token), {}, session)
    except SourceError:
        return ""
    name = data.get("name") if isinstance(data, dict) else None
    return plain_line(name, 100) if isinstance(name, str) else ""


def parse(data: Any, token: str) -> list[Posting]:
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise SourceError(f"{SOURCE} board {token!r}: unexpected response shape")
    postings = []
    for job in data["jobs"]:
        try:
            postings.append(_to_posting(job, token))
        except (ValueError, TypeError) as exc:
            job_id = short_id(job.get("id") if isinstance(job, dict) else None)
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
    location_name = text(location.get("name"))
    return Posting(
        source=SOURCE,
        source_id=str(job_id),
        company=text(job.get("company_name")) or token,
        title=require_text(job, "title"),
        url=require_text(job, "absolute_url"),
        location=location_name,
        remote=_remote(location_name, job.get("metadata")),
        description=html_to_text(html.unescape(text(job.get("content")))),
        pay=_pay_ranges(job.get("pay_input_ranges"), token, job_id),
        company_url=BOARD_PAGE.format(board=token),
        posted=utc_date(job.get("first_published")),
    )


def _pay_ranges(raw: Any, token: str, job_id: Any) -> tuple[Pay, ...]:
    if not isinstance(raw, list):
        return ()
    seen: dict[tuple, Pay] = {}
    for item in raw:
        try:
            pay = _to_pay(item)
        except (ValueError, TypeError) as exc:
            shown = short_id(job_id)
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
    label = text(item.get("title"))
    amount = high if high is not None else low
    interval, guessed = interval_from_title(label, amount if amount is not None else 0)
    return Pay(
        min=low,
        max=high,
        currency=text(item.get("currency_type")),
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
        if not isinstance(item, dict) or text(item.get("name")).lower() != "workplace type":
            continue
        value = text(item.get("value")).lower()
        if value in _REMOTE_VALUES:
            return True
        if value in _NOT_REMOTE_VALUES:
            return False
    return None
