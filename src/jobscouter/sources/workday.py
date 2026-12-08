"""Workday career sites as a source (ADR 0021)."""

import dataclasses
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import requests

from jobscouter.config import WORKDAY_PATTERN
from jobscouter.location import says_remote
from jobscouter.posting import Posting
from jobscouter.sources import SourceError
from jobscouter.sources._fetch import (
    Pacer,
    RateLimited,
    request_json,
    require_text,
    short_id,
    text,
    utc_date,
)
from jobscouter.sources._html import html_to_text, tidy_text

SOURCE = "workday"
HOST = "https://{company}.{server}.myworkdayjobs.com"
LIST_URL = HOST + "/wday/cxs/{company}/{site}/jobs"
DETAIL_URL = HOST + "/wday/cxs/{company}/{site}{path}"
PAGE_URL = HOST + "/{site}"
PAGE_SIZE = 20
MAX_PAGES = 250
NOT_FOUND = frozenset({404, 422})
NOT_FOUND_HINT = "check the Workday board in watchlist.yml"
# Workday rate-limits by caller across all its sites (ADR 0021).
RETRY_WAITS = (30, 60)
PACER = Pacer(1.0)
# Set from watchlist.yml `workday_user_agent` (ADR 0021).
USER_AGENT: str | None = None
MAX_SOURCE_ID = 128
_PATH = re.compile(r"/job/[^?#\s]{1,400}")
_POSTED = re.compile(r"Posted (Today|Yesterday|(\d{1,3})\+? Days? Ago)")
_ID_CHARS = re.compile(r"[^A-Za-z0-9._-]")
_COUNTRY = re.compile(r"[A-Z]{2}")

# Gets a job's title and list location; False skips its details.
Wanted = Callable[[str, str], bool]
# Gets a uid; returns the stored posting, if any.
Known = Callable[[str], Posting | None]

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Board:
    company: str
    server: str
    site: str

    @property
    def name(self) -> str:
        return f"{self.company}.{self.server}/{self.site}"


def parse_board(board: str) -> Board:
    if not isinstance(board, str) or not re.fullmatch(WORKDAY_PATTERN, board):
        raise SourceError(f"{SOURCE}: invalid board {board!r} (use company.wdN/site)")
    host, site = board.split("/", 1)
    company, server = host.split(".", 1)
    return Board(company, server, site)


def fetch(
    board: str,
    session: requests.Session | None = None,
    wanted: Wanted | None = None,
    known: Known | None = None,
    today: date | None = None,
) -> list[Posting]:
    parsed = parse_board(board)
    http = session or requests.Session()
    postings = []
    for job in _list_all(parsed, board, http):
        try:
            postings.append(_posting(job, parsed, http, wanted, known, today or date.today()))
        except (ValueError, TypeError) as exc:
            job_id = short_id(job.get("externalPath") if isinstance(job, dict) else None)
            log.warning("%s %s: skipped posting %s: %s", SOURCE, board, job_id, exc)
    return postings


def count(board: str, session: requests.Session | None = None) -> int:
    # One list request; the number of open jobs on the board.
    parsed = parse_board(board)
    data = _page(parsed, board, 0, session or requests.Session())
    total = data.get("total")
    return total if isinstance(total, int) and not isinstance(total, bool) else 0


def _list_all(board: Board, name: str, http: requests.Session) -> list[Any]:
    jobs: list[Any] = []
    total: int | None = None
    for page in range(MAX_PAGES):
        data = _page(board, name, page * PAGE_SIZE, http)
        if total is None:
            found = data.get("total")
            total = found if isinstance(found, int) and not isinstance(found, bool) else -1
        batch = data["jobPostings"]
        jobs += batch
        if not batch or 0 <= total <= len(jobs):
            return jobs
    log.warning("%s %s: stopped after %d jobs", SOURCE, name, len(jobs))
    return jobs


def _page(board: Board, name: str, offset: int, http: requests.Session) -> dict:
    body = {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": offset, "searchText": ""}
    data = request_json(
        SOURCE,
        name,
        LIST_URL.format(company=board.company, server=board.server, site=board.site),
        body=body,
        session=http,
        not_found_hint=NOT_FOUND_HINT,
        not_found=NOT_FOUND,
        waits=RETRY_WAITS,
        pacer=PACER,
        user_agent=USER_AGENT,
    )
    if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
        raise SourceError(f"{SOURCE} board {name!r}: unexpected response shape")
    return data


def _posting(
    job: Any,
    board: Board,
    http: requests.Session,
    wanted: Wanted | None,
    known: Known | None,
    today: date,
) -> Posting:
    if not isinstance(job, dict):
        raise TypeError("job is not an object")
    path = require_text(job, "externalPath")
    if not _PATH.fullmatch(path):
        raise ValueError("unexpected job path")
    title = tidy_text(require_text(job, "title"))
    location = text(job.get("locationsText"))
    listed = Posting(
        source=SOURCE,
        source_id=_source_id(board.company, path),
        company=board.company,
        title=title,
        url=PAGE_URL.format(company=board.company, server=board.server, site=board.site) + path,
        location=location,
        remote=_remote(location, job.get("remoteType")),
        description="",
        company_url=PAGE_URL.format(company=board.company, server=board.server, site=board.site),
        posted=_relative_date(job.get("postedOn"), today),
    )
    if wanted is not None and not wanted(title, location):
        return listed
    stored = known(listed.uid) if known is not None else None
    if stored is not None and stored.description:
        return stored
    url = DETAIL_URL.format(company=board.company, server=board.server, site=board.site, path=path)
    try:
        data = request_json(
            SOURCE,
            board.name,
            url,
            session=http,
            not_found=NOT_FOUND,
            waits=RETRY_WAITS,
            pacer=PACER,
            user_agent=USER_AGENT,
        )
        return _detailed(listed, data)
    except RateLimited:
        raise
    except (SourceError, ValueError, TypeError) as exc:
        log.warning("%s %s: kept %s without details: %s", SOURCE, board.name, short_id(path), exc)
        return listed


def _detailed(listed: Posting, data: Any) -> Posting:
    info = data.get("jobPostingInfo") if isinstance(data, dict) else None
    if not isinstance(info, dict):
        raise ValueError("no jobPostingInfo")
    places = [text(info.get("location"))]
    extra = info.get("additionalLocations")
    places += [text(p) for p in extra] if isinstance(extra, list) else []
    location = "; ".join(p for p in places if p) or listed.location
    remote = _remote(location, info.get("remoteType"))
    return dataclasses.replace(
        listed,
        location=location,
        remote=remote if remote is not None else listed.remote,
        description=html_to_text(text(info.get("jobDescription"))),
        country=_country(info.get("jobRequisitionLocation")),
        posted=utc_date(info.get("startDate")) or listed.posted,
    )


def _source_id(company: str, path: str) -> str:
    last = _ID_CHARS.sub("-", path.rstrip("/").rsplit("/", 1)[-1])
    room = MAX_SOURCE_ID - len(company) - 1
    if not last.strip("-") or room < 1:
        raise ValueError("job path has no usable id")
    return f"{company}.{last[-room:]}"


def _remote(location: str, remote_type: Any) -> bool | None:
    if says_remote(location) or "remote" in text(remote_type).lower():
        return True
    return None


def _country(place: Any) -> str:
    country = place.get("country") if isinstance(place, dict) else None
    code = text(country.get("alpha2Code")) if isinstance(country, dict) else ""
    return code if _COUNTRY.fullmatch(code) else ""


def _relative_date(value: Any, today: date) -> str:
    match = _POSTED.fullmatch(text(value))
    if match is None or "+" in match.group(0):
        return ""
    days = {"Today": 0, "Yesterday": 1}.get(match.group(1))
    days = days if days is not None else int(match.group(2))
    return (today - timedelta(days=days)).isoformat()
