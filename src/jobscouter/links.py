"""Read job links and check the boards behind them (ADR 0019)."""

import re
from collections.abc import Mapping, Set
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import requests

from jobscouter.config import SLUG_PATTERN, WORKDAY_PATTERN
from jobscouter.find import SOURCES, guesses
from jobscouter.formatting import plain_line
from jobscouter.posting import Posting
from jobscouter.sources import (
    BoardNotFound,
    SourceError,
    greenhouse,
    rippling,
    smartrecruiters,
    workday,
)

BOARD, EMBEDDED, WORKDAY = "board", "embedded", "workday"
SMARTRECRUITERS, RIPPLING = "smartrecruiters", "rippling"
OTHER_SYSTEM, JOB_SITE, UNKNOWN, NOT_A_LINK = "other system", "job site", "unknown", "not a link"
BOARD_HOSTS = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
}
BOARD_LINKS = {
    "greenhouse": "job-boards.greenhouse.io/<board>",
    "lever": "jobs.lever.co/<board>",
    "ashby": "jobs.ashbyhq.com/<board>",
}
EMBED_PARAMS = {"gh_jid": "greenhouse", "ashby_jid": "ashby"}
WORKDAY_DOMAINS = ("myworkdayjobs.com", "myworkdaysite.com")
SMARTRECRUITERS_HOSTS = ("jobs.smartrecruiters.com", "careers.smartrecruiters.com")
RIPPLING_HOST = "ats.rippling.com"
OTHER_SYSTEMS = {
    "eu.greenhouse.io": "Greenhouse EU",
    "jobs.eu.lever.co": "Lever EU",
    "ultipro.com": "UKG (UltiPro)",
    "icims.com": "iCIMS",
    "workable.com": "Workable",
    "bamboohr.com": "BambooHR",
    "jobvite.com": "Jobvite",
    "taleo.net": "Taleo",
    "successfactors.com": "SAP SuccessFactors",
    "recruitee.com": "Recruitee",
    "teamtailor.com": "Teamtailor",
    "breezy.hr": "Breezy HR",
    "applytojob.com": "JazzHR",
}
JOB_SITES = {
    "linkedin.com": "LinkedIn",
    "indeed.com": "Indeed",
    "glassdoor.com": "Glassdoor",
    "ziprecruiter.com": "ZipRecruiter",
    "monster.com": "Monster",
    "dice.com": "Dice",
    "talent.com": "Talent.com",
    "jobleads.com": "JobLeads",
    "bebee.com": "BeBee",
    "jobright.ai": "Jobright",
    "recruit.net": "Recruit.net",
    "remote.com": "Remote.com",
    "builtin.com": "Built In",
    "wellfound.com": "Wellfound",
    "simplyhired.com": "SimplyHired",
    "jobgether.com": "Jobgether",
}
_JOB_IDS = {"greenhouse": re.compile(r"\d{1,20}"), "ashby": re.compile(r"[0-9a-fA-F-]{36}")}
_HOST_PREFIXES = ("www.", "careers.", "jobs.")
_LOCALE = re.compile(r"[a-z]{2}(-[A-Z]{2})?")
_COUNTRY_SECOND_LEVEL = {"co", "com", "org", "net"}
_COMPANY_SUFFIXES = ("inc", "hq")
MAX_SHOWN = 120
# How to turn on a source that is off by default.
TURN_ON = {"smartrecruiters": "set use_smartrecruiters: true in watchlist.yml (ADR 0022)"}
# Sources checked with one list request instead of a full fetch.
COUNTERS = {workday.SOURCE: workday.count, rippling.SOURCE: rippling.count}
_SMARTRECRUITERS_PAGES = {"oneclick-ui", "external-referrals"}


@dataclass(frozen=True, slots=True)
class Link:
    url: str
    kind: str
    source: str = ""
    board: str = ""
    job_id: str = ""
    host: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class Checked:
    text: str
    add: tuple[str, str] | None = None
    key: tuple[str, str] | None = None


def classify(url: str) -> Link:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return Link(url, NOT_A_LINK)
    host = parts.hostname.lower()
    segments = [s for s in parts.path.split("/") if s]
    query = parse_qs(parts.query)
    if host in SMARTRECRUITERS_HOSTS:
        return _smartrecruiters_link(url, segments)
    if host == RIPPLING_HOST:
        return _rippling_link(url, segments)
    if name := _match(host, OTHER_SYSTEMS):
        return Link(url, OTHER_SYSTEM, note=name)
    if host in BOARD_HOSTS:
        return _board_link(url, BOARD_HOSTS[host], segments, query)
    for param, source in EMBED_PARAMS.items():
        value = query.get(param, [""])[0]
        if _JOB_IDS[source].fullmatch(value):
            return Link(url, EMBEDDED, source, job_id=value, host=_site(host))
    if _match(host, dict.fromkeys(WORKDAY_DOMAINS, "Workday")):
        return _workday_link(url, host, segments)
    if name := _match(host, JOB_SITES):
        return Link(url, JOB_SITE, note=name)
    return Link(url, UNKNOWN)


def embedded_guesses(host: str) -> list[str]:
    labels = host.split(".")
    two_part = len(labels) >= 3 and labels[-2] in _COUNTRY_SECOND_LEVEL and len(labels[-1]) == 2
    if two_part:
        core, base = labels[-3], [labels[-3]]
    else:
        core = labels[-2] if len(labels) >= 2 else labels[0]
        base = guesses(".".join(labels[-2:]))
    found = base + [core + suffix for suffix in _COMPANY_SUFFIXES]
    return [g for g in dict.fromkeys(found) if re.fullmatch(SLUG_PATTERN, g)]


def key_of(link: Link) -> tuple[str, str] | None:
    return (link.source, link.board.lower()) if link.kind == BOARD else None


def check(
    link: Link,
    watched: Set[tuple[str, str]],
    ruled_out: Mapping[tuple[str, str], str],
    session: requests.Session,
    off: Set[str] = frozenset(),
) -> Checked:
    if link.kind == BOARD and link.source in off:
        name = f"{link.source}:{link.board}"
        return Checked(f"{name}: turned off; to add it, {TURN_ON[link.source]}", key=key_of(link))
    if link.kind == BOARD:
        return _check_board(link, watched, ruled_out, session)
    if link.kind == EMBEDDED:
        return _check_embedded(link, watched, ruled_out, session)
    return Checked(_no_board(link))


def known(key: tuple[str, str], watched: Set, ruled_out: Mapping) -> str:
    if key in watched:
        return "already watched"
    if key in ruled_out:
        reason = plain_line(ruled_out[key], 100)
        return "ruled out in boards.csv" + (f" ({reason})" if reason else "")
    return ""


def shown(url: str) -> str:
    return plain_line(url, MAX_SHOWN)


def _board_link(url: str, source: str, segments: list[str], query: dict) -> Link:
    if source == "greenhouse" and segments[:1] == ["embed"]:
        board, job_id = query.get("for", [""])[0], query.get("token", [""])[0]
    else:
        board = segments[0] if segments else ""
        job_index = 2 if source == "greenhouse" else 1
        job_id = segments[job_index] if len(segments) > job_index else ""
        if source == "greenhouse" and len(segments) > 1 and segments[1] != "jobs":
            job_id = ""
    if not re.fullmatch(SLUG_PATTERN, board):
        return Link(url, UNKNOWN)
    return Link(url, BOARD, source, board, job_id)


def _workday_link(url: str, host: str, segments: list[str]) -> Link:
    # company.wdN.myworkdayjobs.com/[locale/]site/...
    # wdN.myworkdaysite.com/[locale/]recruiting/company/site/...
    labels = host.split(".")
    if segments and _LOCALE.fullmatch(segments[0]):
        segments = segments[1:]
    if len(labels) == 4 and labels[2:] == ["myworkdayjobs", "com"] and segments:
        company, server, site, rest = labels[0], labels[1], segments[0], segments[1:]
    elif len(labels) == 3 and labels[1:] == ["myworkdaysite", "com"] and len(segments) >= 3:
        company, server, site, rest = segments[1], labels[0], segments[2], segments[3:]
        if segments[0] != "recruiting":
            return Link(url, WORKDAY, note="Workday")
    else:
        return Link(url, WORKDAY, note="Workday")
    board = f"{company.lower()}.{server}/{site}"
    if not re.fullmatch(WORKDAY_PATTERN, board):
        return Link(url, WORKDAY, note="Workday")
    return Link(url, BOARD, workday.SOURCE, board, "/".join(rest))


def _smartrecruiters_link(url: str, segments: list[str]) -> Link:
    # jobs.smartrecruiters.com/<company>/<id>[-title] or careers.smartrecruiters.com/<company>
    board = segments[0] if segments else ""
    if not re.fullmatch(SLUG_PATTERN, board) or board.lower() in _SMARTRECRUITERS_PAGES:
        return Link(url, SMARTRECRUITERS, note="SmartRecruiters")
    job_id = segments[1].split("-", 1)[0] if len(segments) > 1 else ""
    return Link(url, BOARD, smartrecruiters.SOURCE, board, job_id)


def _rippling_link(url: str, segments: list[str]) -> Link:
    # ats.rippling.com/[locale/]<board>/jobs[/<id>]
    if len(segments) > 2 and _LOCALE.fullmatch(segments[0]) and segments[2] == "jobs":
        segments = segments[1:]
    if len(segments) < 2 or segments[1] != "jobs" or not re.fullmatch(SLUG_PATTERN, segments[0]):
        return Link(url, RIPPLING, note="Rippling")
    job_id = segments[2] if len(segments) > 2 else ""
    return Link(url, BOARD, rippling.SOURCE, segments[0], job_id)


def _check_board(
    link: Link, watched: Set, ruled_out: Mapping, session: requests.Session
) -> Checked:
    key = key_of(link)
    name = f"{link.source}:{link.board}"
    if already := known(key, watched, ruled_out):
        return Checked(f"{name} {already}", key=key)
    if link.source in COUNTERS:
        return _check_count(link, name, key, session)
    if link.source == smartrecruiters.SOURCE:
        return _check_smartrecruiters(link, name, key, session)
    try:
        jobs = SOURCES[link.source](link.board, session=session)
    except BoardNotFound:
        return Checked(f"{name} no longer exists (the company may have moved)", key=key)
    except SourceError as exc:
        return Checked(f"{name}: couldn't check ({plain_line(str(exc))})", key=key)
    return _found(link.source, link.board, jobs, session)


def _check_count(
    link: Link, name: str, key: tuple[str, str] | None, session: requests.Session
) -> Checked:
    try:
        jobs = COUNTERS[link.source](link.board, session)
    except BoardNotFound:
        return Checked(f"{name} no longer exists (the company may have moved)", key=key)
    except SourceError as exc:
        return Checked(f"{name}: couldn't check ({plain_line(str(exc))})", key=key)
    text = f"{name} ({jobs} jobs): added to the watchlist"
    return Checked(text, (link.source, link.board), key)


def _check_smartrecruiters(
    link: Link, name: str, key: tuple[str, str] | None, session: requests.Session
) -> Checked:
    try:
        jobs = smartrecruiters.count(link.board, session)
    except SourceError as exc:
        return Checked(f"{name}: couldn't check ({plain_line(str(exc))})", key=key)
    if not jobs:
        return Checked(f"{name} has no open jobs, or the company name is wrong; not added", key=key)
    text = f"{name} ({jobs} jobs): added to the watchlist"
    return Checked(text, (link.source, link.board), key)


def _check_embedded(
    link: Link, watched: Set, ruled_out: Mapping, session: requests.Session
) -> Checked:
    tried = embedded_guesses(link.host)
    first: tuple[str, list[Posting]] | None = None
    errors = []
    for slug in tried:
        try:
            jobs = SOURCES[link.source](slug, session=session)
        except BoardNotFound:
            continue
        except SourceError as exc:
            errors.append(plain_line(str(exc)))
            continue
        if any(p.source_id == link.job_id for p in jobs):
            return _embedded_found(link, slug, jobs, watched, ruled_out, session, guessed=False)
        if jobs and first is None:
            first = (slug, jobs)
    if first is not None:
        return _embedded_found(link, *first, watched, ruled_out, session, guessed=True)
    if errors:
        return Checked(f"{link.source} board on {link.host}: couldn't check ({errors[0]})")
    example = BOARD_LINKS[link.source]
    return Checked(
        f"{link.source} board on {link.host}, but its name isn't {', '.join(tried)}. "
        f"Open a job on the company's careers page and paste the {example} link it leads to"
    )


def _embedded_found(
    link: Link,
    slug: str,
    jobs: list[Posting],
    watched: Set,
    ruled_out: Mapping,
    session: requests.Session,
    guessed: bool,
) -> Checked:
    key = (link.source, slug.lower())
    how = (
        f"name guessed from {link.host}; check it's the right company"
        if guessed
        else "confirmed by the job in the link"
    )
    if already := known(key, watched, ruled_out):
        return Checked(f"{link.source}:{slug} ({how}) {already}", key=key)
    found = _found(link.source, slug, jobs, session)
    return Checked(f"{found.text}; {how}", found.add, found.key)


def _found(source: str, slug: str, jobs: list[Posting], session: requests.Session) -> Checked:
    display = greenhouse.board_name(slug, session) if source == "greenhouse" else ""
    named = f', board name "{plain_line(display, 80)}"' if display else ""
    text = f"{source}:{slug} ({len(jobs)} jobs{named}): added to the watchlist"
    return Checked(text, (source, slug), (source, slug.lower()))


def _no_board(link: Link) -> str:
    if link.kind == WORKDAY:
        return (
            "Workday link without a career site in it. "
            "Paste a link from the company's site, like <company>.wd5.myworkdayjobs.com/<site>"
        )
    if link.kind == RIPPLING:
        return (
            "Rippling link without a board in it. Paste a link like ats.rippling.com/<board>/jobs"
        )
    if link.kind == SMARTRECRUITERS:
        return (
            "SmartRecruiters link without a company in it. "
            "Paste a link like jobs.smartrecruiters.com/<Company>/<job>"
        )
    if link.kind == OTHER_SYSTEM:
        return f"{link.note} board: not supported"
    if link.kind == JOB_SITE:
        return (
            f"{link.note} is a job site, not a company board. "
            "Open the posting and paste the company's own apply link"
        )
    if link.kind == NOT_A_LINK:
        return "not a web link"
    return 'no job board found in this link. If it\'s a company, try `jobscouter find "Company"`'


def _match(host: str, domains: dict[str, str]) -> str:
    for domain, name in domains.items():
        if host == domain or host.endswith("." + domain):
            return name
    return ""


def _site(host: str) -> str:
    for prefix in _HOST_PREFIXES:
        if host.startswith(prefix) and host.count(".") > 1:
            return host[len(prefix) :]
    return host
