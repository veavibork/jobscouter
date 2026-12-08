"""Ashby job board source."""

import logging
import re
from typing import Any

import pycountry
import requests

from jobscouter.posting import Pay, PayInterval, Posting
from jobscouter.sources import SourceError
from jobscouter.sources._fetch import (
    amount,
    check_slug,
    get_json,
    require_text,
    short_id,
    text,
    utc_date,
)
from jobscouter.sources._html import html_to_text, tidy_text

SOURCE = "ashby"
API_URL = "https://api.ashbyhq.com/posting-api/job-board/{board}"
BOARD_PAGE = "https://jobs.ashbyhq.com/{board}"
PARAMS = {"includeCompensation": "true"}
MAX_LABEL = 100

_INTERVAL_VALUE = re.compile(r"^1 (YEAR|MONTH|WEEK|DAY|HOUR)$")
_INTERVALS = {
    "YEAR": PayInterval.YEAR,
    "MONTH": PayInterval.MONTH,
    "WEEK": PayInterval.WEEK,
    "DAY": PayInterval.DAY,
    "HOUR": PayInterval.HOUR,
}
_WORKPLACE = {"remote": True, "hybrid": False, "onsite": False, "on-site": False}

log = logging.getLogger(__name__)


def fetch(token: str, session: requests.Session | None = None) -> list[Posting]:
    check_slug(SOURCE, token)
    data = get_json(SOURCE, token, API_URL.format(board=token), PARAMS, session)
    return parse(data, token)


def parse(data: Any, token: str) -> list[Posting]:
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise SourceError(f"{SOURCE} board {token!r}: unexpected response shape")
    postings = []
    for job in data["jobs"]:
        if isinstance(job, dict) and job.get("isListed") is False:
            continue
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
    location = _location(job)
    return Posting(
        source=SOURCE,
        source_id=job_id,
        company=token,
        title=require_text(job, "title"),
        url=require_text(job, "jobUrl"),
        location=location,
        remote=_remote(job.get("workplaceType"), job.get("isRemote"), location),
        description=_description(job),
        pay=_pay(job.get("compensation"), token, job_id),
        company_url=BOARD_PAGE.format(board=token),
        country=_country(job.get("address")),
        posted=utc_date(job.get("publishedAt")),
    )


def _location(job: dict) -> str:
    names = [text(job.get("location"))]
    secondary = job.get("secondaryLocations")
    for item in secondary if isinstance(secondary, list) else []:
        if isinstance(item, dict):
            names.append(text(item.get("location")))
    return "; ".join(n for n in names if n)


def _remote(workplace: Any, is_remote: Any, location: str) -> bool | None:
    value = text(workplace).lower()
    if value in _WORKPLACE:
        return _WORKPLACE[value]
    if isinstance(is_remote, bool):
        return is_remote
    return True if "remote" in location.lower() else None


def _description(job: dict) -> str:
    plain = tidy_text(text(job.get("descriptionPlain")))
    return plain or html_to_text(text(job.get("descriptionHtml")))


def _country(address: Any) -> str:
    postal = address.get("postalAddress") if isinstance(address, dict) else None
    name = text(postal.get("addressCountry")) if isinstance(postal, dict) else ""
    if not name:
        return ""
    try:
        return pycountry.countries.lookup(name).alpha_2
    except LookupError:
        return ""


def _pay(compensation: Any, token: str, job_id: str) -> tuple[Pay, ...]:
    tiers = compensation.get("compensationTiers") if isinstance(compensation, dict) else None
    found: dict[tuple, Pay] = {}
    for tier in tiers if isinstance(tiers, list) else []:
        if not isinstance(tier, dict) or not isinstance(tier.get("components"), list):
            continue
        label = text(tier.get("title"))[:MAX_LABEL]
        for component in tier["components"]:
            if not isinstance(component, dict) or component.get("compensationType") != "Salary":
                continue
            try:
                pay = _to_pay(component, label)
            except (ValueError, TypeError) as exc:
                shown = short_id(job_id)
                log.warning("%s %s: skipped pay range on posting %s: %s", SOURCE, token, shown, exc)
                continue
            found.setdefault((pay.min, pay.max, pay.currency, pay.interval, pay.label), pay)
    return tuple(found.values())


def _to_pay(component: dict, label: str) -> Pay:
    interval = parse_interval(component.get("interval"))
    if interval is None:
        raise ValueError(f"unknown pay interval {short_id(component.get('interval'))}")
    return Pay(
        min=amount(component.get("minValue")),
        max=amount(component.get("maxValue")),
        currency=text(component.get("currencyCode")),
        interval=interval,
        label=label,
    )
