"""Find new job boards on Cargo's GTM engineer job board (ADR 0024)."""

import csv
import io
import json
import os
import re
from collections.abc import Callable, Mapping, Set
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import requests

from jobscouter import links
from jobscouter.config import Filters
from jobscouter.filters import phrase_matcher
from jobscouter.find import SOURCES as GUESS_SOURCES
from jobscouter.find import guesses
from jobscouter.formatting import csv_safe, plain_line
from jobscouter.kaggle import country_code
from jobscouter.posting import Posting
from jobscouter.sources import BoardNotFound, SourceError

PAGE_URL = "https://www.getcargo.ai/jobs"
STATE_PATH = Path("state") / "cargo.json"
UNPLACED_PATH = Path("cargo_unplaced.csv")
UNPLACED_COLUMNS = ("found", "company", "domain", "title", "link", "reason")
HEADERS = {"User-Agent": "jobscouter"}
TIMEOUT_SECONDS = 60
MAX_BYTES = 20_000_000
MAX_FIELD = 300
_CHUNK = re.compile(r"<script>self\.__next_f\.push\((\[.*?\])\)</script>", re.S)
_LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_JOBS = '{"jobs":['
_SPACE = re.compile(r"\s+")


class CargoError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Row:
    company: str
    domain: str
    title: str
    url: str
    work_mode: str
    country: str


@dataclass(frozen=True, slots=True)
class Page:
    updated: str
    rows: list[Row]


@dataclass
class Placed:
    boards: list[tuple[str, str]] = field(default_factory=list)
    unplaced: list[tuple[Row, str]] = field(default_factory=list)


def fetch_page(session: requests.Session) -> str:
    try:
        with session.get(PAGE_URL, headers=HEADERS, timeout=TIMEOUT_SECONDS, stream=True) as resp:
            if not resp.ok:
                raise CargoError(f"Cargo job board: HTTP {resp.status_code}")
            body = b""
            for chunk in resp.iter_content(1 << 20):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise CargoError("Cargo job board page is over the size limit")
    except requests.RequestException as exc:
        raise CargoError(f"couldn't reach Cargo ({type(exc).__name__})") from exc
    return body.decode("utf-8", errors="replace")


def parse(html: str) -> Page:
    updated = _updated(html)
    rows: dict[str, Row] = {}
    for item in _jobs(html):
        row = _row(item)
        if row is not None:
            rows.setdefault(row.url, row)
    if not rows:
        raise CargoError("couldn't find any jobs on the Cargo page (the page may have changed)")
    return Page(updated, list(rows.values()))


def fitting(rows: list[Row], filters: Filters) -> list[Row]:
    # Rows that pass the title and location filters.
    include = phrase_matcher(filters.titles.include_any)
    exclude = phrase_matcher(filters.titles.exclude_any)
    countries = set(filters.location.countries)
    kept = []
    for row in rows:
        if filters.location.remote_only and row.work_mode != "remote":
            continue
        if countries and country_code(row.country) not in countries:
            continue
        if include is not None and not include.search(row.title):
            continue
        if exclude is not None and exclude.search(row.title):
            continue
        kept.append(row)
    return kept


def place(
    rows: list[Row],
    ruled_out: Mapping[tuple[str, str], str],
    session: requests.Session,
    say: Callable[[str], None],
) -> Placed:
    # Board links give their board; other links try the company's name and domain.
    placed = Placed()
    found: dict[tuple[str, str], str] = {}
    fetched: dict[tuple[str, str], list[Posting] | str | None] = {}
    for number, row in enumerate(rows, start=1):
        say(f"placing Cargo job {number} of {len(rows)}")
        link = links.classify(row.url)
        if link.kind == links.BOARD:
            found.setdefault((link.source, link.board.lower()), link.board)
            continue
        if link.kind in (links.EMBEDDED, links.JOB_SITE, links.UNKNOWN):
            board, reason = _guess(row, link, ruled_out, session, fetched)
            if board is not None:
                found.setdefault((board[0], board[1].lower()), board[1])
                continue
        else:
            reason = _no_board_reason(link)
        placed.unplaced.append((row, reason))
    placed.boards = sorted((source, slug) for (source, _), slug in found.items())
    return placed


def last_checked(home: Path) -> dict[str, Any]:
    try:
        data = json.loads((home / STATE_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def seen_links(state: Mapping[str, Any]) -> set[str]:
    found = state.get("links")
    return {x for x in found if isinstance(x, str)} if isinstance(found, list) else set()


def remember(home: Path, updated: str, links_seen: Set[str]) -> None:
    path = home / STATE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    data = {"updated": updated, "links": sorted(links_seen)}
    temp.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    os.replace(temp, path)


def save_unplaced(home: Path, unplaced: list[tuple[Row, str]], today: str) -> int:
    # Adds rows not already in the file; never removes or changes a row.
    path = home / UNPLACED_PATH
    known: set[str] = set()
    text = ""
    if path.exists():
        text = path.read_text(encoding="utf-8-sig")
        known = {r.get("link", "") for r in csv.DictReader(io.StringIO(text))}
    new = [(row, reason) for row, reason in unplaced if csv_safe(row.url) not in known]
    if not new:
        return 0
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    if not text:
        writer.writerow(UNPLACED_COLUMNS)
    elif not text.endswith("\n"):
        out.write("\n")
    for row, reason in new:
        cells = (today, row.company, row.domain, row.title, row.url, reason)
        writer.writerow([csv_safe(c) for c in cells])
    temp = path.with_suffix(".tmp")
    temp.write_text(text + out.getvalue(), encoding="utf-8")
    os.replace(temp, path)
    return len(new)


def _updated(html: str) -> str:
    for block in _LD.findall(html):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("@type") == "Dataset":
            value = data.get("dateModified")
            if isinstance(value, str) and _ISO_DATE.fullmatch(value) and _is_date(value):
                return value
    raise CargoError("couldn't find the Cargo page's update date (the page may have changed)")


def _jobs(html: str) -> list[Any]:
    for raw in _CHUNK.findall(html):
        if "jobs" not in raw:
            continue
        try:
            chunk = json.loads(raw)
        except ValueError:
            continue
        text = chunk[1] if isinstance(chunk, list) and len(chunk) > 1 else None
        if not isinstance(text, str) or _JOBS not in text:
            continue
        start = text.index(_JOBS) + len(_JOBS) - 1
        try:
            jobs, _ = json.JSONDecoder().raw_decode(text, start)
        except ValueError:
            continue
        if isinstance(jobs, list):
            return jobs
    return []


def _row(item: Any) -> Row | None:
    if not isinstance(item, dict):
        return None
    url = _field(item, "jobUrl")
    title = _field(item, "jobTitle")
    if not title or not url.startswith(("https://", "http://")):
        return None
    return Row(
        company=_field(item, "companyName"),
        domain=_field(item, "companyDomain").lower(),
        title=title,
        url=url,
        work_mode=_field(item, "jobLocation"),
        country=_field(item, "country"),
    )


def _field(item: dict, key: str) -> str:
    value = item.get(key)
    return plain_line(value, MAX_FIELD) if isinstance(value, str) else ""


def _guess(
    row: Row,
    link: links.Link,
    ruled_out: Mapping,
    session: requests.Session,
    fetched: dict[tuple[str, str], list[Posting] | str | None],
) -> tuple[tuple[str, str] | None, str]:
    hosts = links.embedded_guesses(link.host) if link.kind == links.EMBEDDED else []
    names = list(dict.fromkeys(guesses(row.company) + guesses(row.domain) + hosts))
    if not names:
        return None, "no board name to try"
    seen: list[str] = []
    for source, fetch in GUESS_SOURCES.items():
        for slug in names:
            key = (source, slug.lower())
            if key in ruled_out:
                continue
            if key not in fetched:
                fetched[key] = _try(fetch, slug, session)
            jobs = fetched[key]
            if jobs is None:
                continue
            if isinstance(jobs, str):
                seen.append(f"{source}:{slug} couldn't be checked")
                continue
            if any(_confirms(row, link, p) for p in jobs):
                return (source, slug), ""
            if jobs:
                seen.append(f"{source}:{slug} has {len(jobs)} jobs, none with this title")
    tried = ", ".join(names)
    if seen:
        return None, f"not confirmed: {'; '.join(seen)}"
    return None, f"not on Greenhouse, Lever or Ashby (tried {tried})"


def _try(fetch: Callable[..., list[Posting]], slug: str, session: requests.Session):
    # The board's jobs; None when it doesn't exist; the error text when it fails.
    try:
        return fetch(slug, session=session)
    except BoardNotFound:
        return None
    except SourceError as exc:
        return str(exc)


def _confirms(row: Row, link: links.Link, posting: Posting) -> bool:
    if link.job_id and posting.source_id == link.job_id:
        return True
    a, b = _norm(row.title), _norm(posting.title)
    return bool(a) and (a in b or b in a)


def _norm(text: str) -> str:
    return _SPACE.sub(" ", text.casefold()).strip()


def _no_board_reason(link: links.Link) -> str:
    if link.kind == links.OTHER_SYSTEM:
        return f"{link.note} board: not supported"
    if link.note:
        return f"{link.note} link without a board in it"
    return "not a usable link"


def _is_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True
