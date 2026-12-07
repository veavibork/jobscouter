"""Lever job board source."""

import logging
import math
import re
from typing import Any

import requests

from jobscouter.posting import Pay, PayInterval, Posting
from jobscouter.sources import SourceError
from jobscouter.sources._fetch import (
    check_slug,
    epoch_ms_date,
    get_json,
    require_text,
    short_id,
    text,
)
from jobscouter.sources._html import html_to_text

SOURCE = "lever"
API_URL = "https://api.lever.co/v0/postings/{board}"
BOARD_PAGE = "https://jobs.lever.co/{board}"
PARAMS = {"mode": "json"}
NOT_FOUND_HINT = "check the slug in watchlist.yml (EU-hosted Lever boards are not supported)"
PLACEHOLDER_BELOW = 10
THOUSANDS_BELOW = 1000
THOUSANDS_LABEL = "read as thousands"

_INTERVALS = {
    "year": PayInterval.YEAR,
    "month": PayInterval.MONTH,
    "week": PayInterval.WEEK,
    "day": PayInterval.DAY,
    "hour": PayInterval.HOUR,
}
_INTERVAL_VALUE = re.compile(r"^per-(year|month|week|day|hour)-(salary|wage)$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_REMOTE_VALUES = {"remote"}
_NOT_REMOTE_VALUES = {"hybrid", "onsite", "on-site"}

log = logging.getLogger(__name__)


class _Placeholder(ValueError):
    pass


def fetch(token: str, session: requests.Session | None = None) -> list[Posting]:
    check_slug(SOURCE, token)
    url = API_URL.format(board=token)
    data = get_json(SOURCE, token, url, PARAMS, session, not_found_hint=NOT_FOUND_HINT)
    return parse(data, token)


def parse(data: Any, token: str) -> list[Posting]:
    if not isinstance(data, list):
        raise SourceError(f"{SOURCE} board {token!r}: unexpected response shape")
    postings = []
    for job in data:
        try:
            postings.append(_to_posting(job, token))
        except (ValueError, TypeError) as exc:
            job_id = short_id(job.get("id") if isinstance(job, dict) else None)
            log.warning("%s %s: skipped posting %s: %s", SOURCE, token, job_id, exc)
    return postings


def parse_interval(value: Any) -> PayInterval | None:
    match = _INTERVAL_VALUE.fullmatch(value) if isinstance(value, str) else None
    return _INTERVALS[match.group(1)] if match else None


def _to_posting(job: Any, token: str) -> Posting:
    if not isinstance(job, dict):
        raise TypeError("job is not an object")
    job_id = require_text(job, "id")
    categories = job.get("categories") if isinstance(job.get("categories"), dict) else {}
    location = _location(categories)
    country = text(job.get("country"))
    return Posting(
        source=SOURCE,
        source_id=job_id,
        company=token,
        title=require_text(job, "text"),
        url=require_text(job, "hostedUrl"),
        location=location,
        remote=_remote(job.get("workplaceType"), location),
        description=_description(job),
        pay=_pay(job.get("salaryRange"), token, job_id),
        company_url=BOARD_PAGE.format(board=token),
        country=country if _COUNTRY.fullmatch(country) else "",
        posted=epoch_ms_date(job.get("createdAt")),
    )


def _location(categories: dict) -> str:
    many = categories.get("allLocations")
    names = [text(n) for n in many] if isinstance(many, list) else []
    return "; ".join(n for n in names if n) or text(categories.get("location"))


def _remote(workplace: Any, location: str) -> bool | None:
    value = text(workplace).lower()
    if value in _REMOTE_VALUES:
        return True
    if value in _NOT_REMOTE_VALUES:
        return False
    return True if "remote" in location.lower() else None


def _description(job: dict) -> str:
    parts = [text(job.get("descriptionPlain"))]
    for item in job.get("lists") if isinstance(job.get("lists"), list) else []:
        if isinstance(item, dict):
            parts.append(text(item.get("text")))
            parts.append(html_to_text(text(item.get("content"))))
    parts.append(text(job.get("additionalPlain")))
    parts.append(text(job.get("salaryDescriptionPlain")))
    return "\n\n".join(p for p in parts if p)


def _pay(raw: Any, token: str, job_id: str) -> tuple[Pay, ...]:
    if raw is None:
        return ()
    shown = short_id(job_id)
    try:
        return (_to_pay(raw),)
    except _Placeholder as exc:
        log.warning("%s %s: ignored placeholder pay on %s: %s", SOURCE, token, shown, exc)
    except (ValueError, TypeError) as exc:
        log.warning("%s %s: skipped pay range on posting %s: %s", SOURCE, token, shown, exc)
    return ()


def _to_pay(raw: Any) -> Pay:
    if not isinstance(raw, dict):
        raise TypeError("salaryRange is not an object")
    interval = parse_interval(raw.get("interval"))
    if interval is None:
        raise ValueError(f"unknown pay interval {short_id(raw.get('interval'))}")
    low, high = _amount(raw.get("min")), _amount(raw.get("max"))
    label = ""
    given = [v for v in (low, high) if v is not None]
    top = max(given) if given else None
    if interval is PayInterval.YEAR and top is not None and top < THOUSANDS_BELOW:
        if top < PLACEHOLDER_BELOW:
            raise _Placeholder(f"annual amount {top} is too small to be real")
        low, high = _times_1000(low), _times_1000(high)
        label = THOUSANDS_LABEL
    return Pay(
        min=low,
        max=high,
        currency=text(raw.get("currency")),
        interval=interval,
        label=label,
    )


def _amount(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"pay amount must be a number, got {type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError("pay amount must be finite")
    return value


def _times_1000(value: float | None) -> float | None:
    return None if value is None else value * 1000
