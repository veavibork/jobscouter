"""SmartRecruiters company boards as a source (ADR 0022)."""

import dataclasses
import logging
import re
from collections.abc import Callable
from typing import Any

import requests

from jobscouter.posting import Posting
from jobscouter.sources import SourceError
from jobscouter.sources._fetch import check_slug, get_json, require_text, short_id, text, utc_date
from jobscouter.sources._html import html_to_text, tidy_text

SOURCE = "smartrecruiters"
LIST_URL = "https://api.smartrecruiters.com/v1/companies/{board}/postings"
DETAIL_URL = LIST_URL + "/{job_id}"
JOB_PAGE = "https://jobs.smartrecruiters.com/{board}/{job_id}"
BOARD_PAGE = "https://careers.smartrecruiters.com/{board}"
PAGE_SIZE = 100
MAX_PAGES = 100
SECTIONS = ("jobDescription", "qualifications", "additionalInformation", "companyDescription")
_JOB_ID = re.compile(r"\d{1,20}")
_COUNTRY = re.compile(r"[a-zA-Z]{2}")
_PUBLIC_PAGE = re.compile(r"https://jobs\.smartrecruiters\.com/[^\s?#]{1,300}")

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
    for job in _list_all(board, http):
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
    return data["totalFound"]


def _list_all(board: str, http: requests.Session) -> list[Any]:
    jobs: list[Any] = []
    total: int | None = None
    for page in range(MAX_PAGES):
        data = _page(board, page * PAGE_SIZE, PAGE_SIZE, http)
        total = data["totalFound"] if total is None else total
        batch = data["content"]
        jobs += batch
        if not batch or total <= len(jobs):
            return jobs
    log.warning("%s %s: stopped after %d jobs", SOURCE, board, len(jobs))
    return jobs


def _page(board: str, offset: int, limit: int, http: requests.Session) -> dict:
    params = {"limit": str(limit), "offset": str(offset)}
    data = get_json(SOURCE, board, LIST_URL.format(board=board), params, http)
    found = data.get("totalFound") if isinstance(data, dict) else None
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("content"), list)
        or not isinstance(found, int)
        or isinstance(found, bool)
    ):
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
    place = job.get("location")
    location = _location(place)
    listed = Posting(
        source=SOURCE,
        source_id=job_id,
        company=board,
        title=title,
        url=JOB_PAGE.format(board=board, job_id=job_id),
        location=location,
        remote=_remote(place),
        description="",
        company_url=BOARD_PAGE.format(board=board),
        country=_country(place),
        posted=utc_date(job.get("releasedDate")),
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
    ad = data.get("jobAd") if isinstance(data, dict) else None
    sections = ad.get("sections") if isinstance(ad, dict) else None
    if not isinstance(sections, dict):
        raise ValueError("no jobAd sections")
    parts = []
    for key in SECTIONS:
        section = sections.get(key)
        body = html_to_text(text(section.get("text"))) if isinstance(section, dict) else ""
        if body:
            parts.append(f"{tidy_text(text(section.get('title')))}\n{body}".strip())
    page = text(data.get("postingUrl"))
    return dataclasses.replace(
        listed,
        url=page if _PUBLIC_PAGE.fullmatch(page) else listed.url,
        description="\n\n".join(parts),
    )


def _location(place: Any) -> str:
    if not isinstance(place, dict):
        return ""
    full = text(place.get("fullLocation"))
    if full:
        return full
    parts = [text(place.get(k)) for k in ("city", "region", "country")]
    return ", ".join(p for p in parts if p)


def _remote(place: Any) -> bool | None:
    remote = place.get("remote") if isinstance(place, dict) else None
    return remote if isinstance(remote, bool) else None


def _country(place: Any) -> str:
    code = text(place.get("country")) if isinstance(place, dict) else ""
    return code.upper() if _COUNTRY.fullmatch(code) else ""
