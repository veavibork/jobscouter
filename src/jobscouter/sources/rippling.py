"""Rippling job boards as a source (ADR 0023)."""

import dataclasses
import logging
import re
from collections.abc import Callable
from typing import Any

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

SOURCE = "rippling"
LIST_URL = "https://ats.rippling.com/api/v2/board/{board}/jobs"
DETAIL_URL = "https://api.rippling.com/platform/api/ats/v1/board/{board}/jobs/{job_id}"
BOARD_PAGE = "https://ats.rippling.com/{board}/jobs"
JOB_PAGE = BOARD_PAGE + "/{job_id}"
PAGE_SIZE = 100
MAX_PAGES = 100
MAX_LABEL = 100
NOT_FOUND_HINT = "check the Rippling board in watchlist.yml"
_JOB_ID = re.compile(r"[0-9a-fA-F-]{36}")
_COUNTRY = re.compile(r"[A-Z]{2}")
_INTERVALS = {
    "YEAR": PayInterval.YEAR,
    "MONTH": PayInterval.MONTH,
    "WEEK": PayInterval.WEEK,
    "DAY": PayInterval.DAY,
    "HOUR": PayInterval.HOUR,
}
_WORKPLACE = {"REMOTE": True, "ON_SITE": False, "HYBRID": False}

# Gets a job's title and list location; False skips its details.
Wanted = Callable[[str, str], bool]
# Gets a uid; returns the stored posting, if any.
Known = Callable[[str], Posting | None]

log = logging.getLogger(__name__)


def fetch(
    board: str,
    session: requests.Session | None = None,
    wanted: Wanted | None = None,
    known: Known | None = None,
) -> list[Posting]:
    check_slug(SOURCE, board)
    http = session or requests.Session()
    postings = []
    for job in _merged(_list_all(board, http)):
        try:
            postings.append(_posting(job, board, http, wanted, known))
        except (ValueError, TypeError) as exc:
            job_id = short_id(job.get("id") if isinstance(job, dict) else None)
            log.warning("%s %s: skipped posting %s: %s", SOURCE, board, job_id, exc)
    return postings


def count(board: str, session: requests.Session | None = None) -> int:
    # One list request; the number of open jobs on the board.
    check_slug(SOURCE, board)
    data = _page(board, 0, 1, session or requests.Session())
    total = data.get("totalItems")
    return total if isinstance(total, int) and not isinstance(total, bool) else len(data["items"])


def _list_all(board: str, http: requests.Session) -> list[Any]:
    jobs: list[Any] = []
    pages: int | None = None
    for page in range(MAX_PAGES):
        data = _page(board, page, PAGE_SIZE, http)
        if pages is None:
            found = data.get("totalPages")
            pages = found if isinstance(found, int) and not isinstance(found, bool) else -1
        batch = data["items"]
        jobs += batch
        if not batch or 0 <= pages <= page + 1:
            return jobs
    log.warning("%s %s: stopped after %d jobs", SOURCE, board, len(jobs))
    return jobs


def _merged(jobs: list[Any]) -> list[Any]:
    # The list repeats a job once per place; keep one, with every place.
    by_id: dict[str, dict] = {}
    merged: list[Any] = []
    for job in jobs:
        job_id = job.get("id") if isinstance(job, dict) else None
        first = by_id.get(job_id) if isinstance(job_id, str) else None
        if first is None:
            if isinstance(job_id, str):
                job = by_id[job_id] = dict(job)
            merged.append(job)
            continue
        places = job.get("locations")
        if isinstance(places, list):
            kept = first.get("locations")
            first["locations"] = (kept if isinstance(kept, list) else []) + places
    return merged


def _page(board: str, page: int, size: int, http: requests.Session) -> dict:
    params = {"page": str(page), "pageSize": str(size)}
    url = LIST_URL.format(board=board)
    data = get_json(SOURCE, board, url, params, http, not_found_hint=NOT_FOUND_HINT)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise SourceError(f"{SOURCE} board {board!r}: unexpected response shape")
    return data


def _posting(
    job: Any,
    board: str,
    http: requests.Session,
    wanted: Wanted | None,
    known: Known | None,
) -> Posting:
    if not isinstance(job, dict):
        raise TypeError("job is not an object")
    job_id = require_text(job, "id")
    if not _JOB_ID.fullmatch(job_id):
        raise ValueError("unexpected job id")
    title = tidy_text(require_text(job, "name"))
    places = [p for p in job.get("locations") or [] if isinstance(p, dict)]
    location = "; ".join(n for n in (text(p.get("name")) for p in places) if n)
    listed = Posting(
        source=SOURCE,
        source_id=job_id,
        company=board,
        title=title,
        url=JOB_PAGE.format(board=board, job_id=job_id),
        location=location,
        remote=_remote(places),
        description="",
        company_url=BOARD_PAGE.format(board=board),
        country=_country(places),
    )
    if wanted is not None and not wanted(title, location):
        return listed
    stored = known(listed.uid) if known is not None else None
    if stored is not None and stored.description:
        return stored
    url = DETAIL_URL.format(board=board, job_id=job_id)
    try:
        data = get_json(SOURCE, board, url, {}, http)
        return _detailed(listed, data)
    except (SourceError, ValueError, TypeError) as exc:
        log.warning("%s %s: kept %s without details: %s", SOURCE, board, short_id(job_id), exc)
        return listed


def _detailed(listed: Posting, data: Any) -> Posting:
    about = data.get("description") if isinstance(data, dict) else None
    if not isinstance(about, dict):
        raise ValueError("no description")
    parts = [html_to_text(text(about.get(key))) for key in ("role", "company")]
    return dataclasses.replace(
        listed,
        description="\n\n".join(p for p in parts if p),
        pay=_pay(data.get("payRangeDetails"), listed.company, listed.source_id),
        posted=utc_date(data.get("createdOn")),
    )


def _remote(places: list[dict]) -> bool | None:
    kinds = [_WORKPLACE.get(text(p.get("workplaceType"))) for p in places]
    if any(k is True for k in kinds):
        return True
    if kinds and all(k is False for k in kinds):
        return False
    return None


def _country(places: list[dict]) -> str:
    codes = {text(p.get("countryCode")) for p in places}
    code = codes.pop() if len(codes) == 1 else ""
    return code if _COUNTRY.fullmatch(code) else ""


def _pay(ranges: Any, board: str, job_id: str) -> tuple[Pay, ...]:
    found: dict[tuple, Pay] = {}
    for item in ranges if isinstance(ranges, list) else []:
        try:
            pay = _to_pay(item)
        except (ValueError, TypeError) as exc:
            log.warning("%s %s: skipped pay range on %s: %s", SOURCE, board, short_id(job_id), exc)
            continue
        found.setdefault((pay.min, pay.max, pay.currency, pay.interval, pay.label), pay)
    return tuple(found.values())


def _to_pay(item: Any) -> Pay:
    if not isinstance(item, dict):
        raise TypeError("pay range is not an object")
    interval = _INTERVALS.get(text(item.get("frequency")))
    if interval is None:
        raise ValueError(f"unknown pay frequency {short_id(item.get('frequency'))}")
    return Pay(
        min=amount(item.get("rangeStart")),
        max=amount(item.get("rangeEnd")),
        currency=text(item.get("currency")),
        interval=interval,
        label=text(item.get("location"))[:MAX_LABEL],
    )
