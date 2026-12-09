"""Deterministic filters 1-5 from the original brief, applied in order."""

import re
from collections.abc import Callable, Iterable, Set
from dataclasses import dataclass
from enum import StrEnum

from jobscouter.config import Filters
from jobscouter.location import classify_us_location, lists_us_alone, says_remote
from jobscouter.posting import Pay, PayInterval, Posting
from jobscouter.workplace import STRONG, WEAK, check_workplace

__all__ = [
    "Drop",
    "FilterResult",
    "Flag",
    "Match",
    "annual_top",
    "apply_filters",
    "classify_us_location",
    "phrase_matcher",
]

ANNUAL_FACTOR = {
    PayInterval.HOUR: 2080,
    PayInterval.DAY: 260,
    PayInterval.WEEK: 52,
    PayInterval.MONTH: 12,
    PayInterval.YEAR: 1,
}
AMBIGUOUS_GUESS_ZONE = (1000, 20000)
AMBIGUOUS_READINGS = (PayInterval.WEEK, PayInterval.MONTH, PayInterval.YEAR)
_REASON_TEXT_LIMIT = 80


class Flag(StrEnum):
    PAY_NOT_LISTED = "pay not listed"
    PAY_INTERVAL_GUESSED = "pay interval guessed"
    LOCATION_UNCLEAR = "location unclear"
    REMOTE_UNCLEAR = "remote unclear"
    POSSIBLY_HYBRID = "possibly hybrid"


@dataclass(frozen=True, slots=True)
class Match:
    posting: Posting
    flags: tuple[Flag, ...] = ()
    best_annual: float | None = None


@dataclass(frozen=True, slots=True)
class Drop:
    posting: Posting
    rule: str
    reason: str


@dataclass(frozen=True, slots=True)
class FilterResult:
    kept: list[Match]
    dropped: list[Drop]


class _Dropped(Exception):
    def __init__(self, rule: str, reason: str) -> None:
        super().__init__(reason)
        self.rule = rule
        self.reason = reason


def annual_top(pay: Pay) -> float:
    top = pay.max if pay.max is not None else pay.min
    return top * ANNUAL_FACTOR[pay.interval]


def phrase_matcher(phrases: Iterable[str]) -> re.Pattern | None:
    parts = []
    for phrase in phrases:
        words = phrase.split()
        if not words:
            continue
        body = r"\s+".join(re.escape(w) for w in words)
        suffix = r"(?:s|es|ing)?" if phrase[-1].isalnum() else ""
        parts.append(rf"(?<![A-Za-z0-9]){body}{suffix}(?![A-Za-z0-9])")
    return re.compile("|".join(parts), re.I) if parts else None


def wanted_check(filters: Filters) -> Callable[[str, str], bool]:
    # Title and location checks that need no description (ADR 0022).
    include = phrase_matcher(filters.titles.include_any)
    exclude = phrase_matcher(filters.titles.exclude_any)

    def wanted(title: str, location: str) -> bool:
        if exclude is not None and exclude.search(title):
            return False
        if include is not None and not include.search(title):
            return False
        return not (filters.location.countries and classify_us_location(location) is False)

    return wanted


def apply_filters(
    postings: Iterable[Posting], filters: Filters, known_uids: Set[str]
) -> FilterResult:
    title_include = phrase_matcher(filters.titles.include_any)
    title_exclude = phrase_matcher(filters.titles.exclude_any)
    desc_exclude = phrase_matcher(filters.description.exclude_any)
    seen_this_run: set[str] = set()
    kept: list[Match] = []
    dropped: list[Drop] = []
    for posting in postings:
        try:
            _check_state(posting, known_uids, seen_this_run)
            flags, best = _check_salary(posting, filters)
            flags += _check_location(posting, filters)
            flags += _check_workplace(posting, filters)
            _check_title(posting, title_include, title_exclude)
            _check_description(posting, desc_exclude)
        except _Dropped as d:
            dropped.append(Drop(posting, d.rule, d.reason))
            continue
        kept.append(Match(posting, tuple(flags), best))
    return FilterResult(kept, dropped)


def _check_state(posting: Posting, known: Set[str], seen_this_run: set[str]) -> None:
    if posting.uid in known:
        raise _Dropped("already seen", "already in decisions.csv")
    if posting.uid in seen_this_run:
        raise _Dropped("duplicate", "same posting appeared earlier in this run")
    seen_this_run.add(posting.uid)


def _check_salary(posting: Posting, filters: Filters) -> tuple[list[Flag], float | None]:
    rule = filters.salary
    ranges = [p for p in posting.pay if p.currency == rule.currency]
    if not ranges:
        if rule.require_listed:
            raise _Dropped("salary", f"no pay range listed in {rule.currency}")
        return [Flag.PAY_NOT_LISTED], None
    all_readings: list[float] = []
    confident: list[float] = []
    ambiguous: list[float] = []
    for pay in ranges:
        readings = _annual_readings(pay)
        all_readings += readings
        qualifying = [r for r in readings if r >= rule.min_annual]
        if not qualifying:
            continue
        if len(readings) > 1:
            ambiguous.append(min(qualifying))
        else:
            confident.append(qualifying[0])
    if confident:
        return [], max(confident)
    if ambiguous:
        return [Flag.PAY_INTERVAL_GUESSED], max(ambiguous)
    raise _Dropped(
        "salary",
        f"top of range ${max(all_readings):,.0f}/yr is below minimum ${rule.min_annual:,}",
    )


def _annual_readings(pay: Pay) -> list[float]:
    top = pay.max if pay.max is not None else pay.min
    low, high = AMBIGUOUS_GUESS_ZONE
    if pay.interval_guessed and low <= top < high:
        return [top * ANNUAL_FACTOR[i] for i in AMBIGUOUS_READINGS]
    return [annual_top(pay)]


def _check_location(posting: Posting, filters: Filters) -> list[Flag]:
    rule = filters.location
    flags = []
    unknown = posting.remote is None
    if rule.remote_only and posting.remote is not True:
        if unknown and lists_us_alone(posting.location) and not says_remote(posting.location):
            flags.append(Flag.REMOTE_UNCLEAR)
        elif not (unknown and says_remote(posting.location)):
            reason = "remote status unknown" if unknown else "not remote"
            raise _Dropped("location", reason)
    if not rule.countries:
        return flags
    verdict = classify_us_location(posting.location, posting.country)
    if verdict is False:
        raise _Dropped("location", f"outside the US: {_clip(posting.location)}")
    return flags + ([Flag.LOCATION_UNCLEAR] if verdict is None else [])


def _check_workplace(posting: Posting, filters: Filters) -> list[Flag]:
    if not filters.location.remote_only:
        return []
    level, evidence = check_workplace(posting)
    if level == STRONG:
        raise _Dropped("hybrid", f"not fully remote: {evidence}")
    return [Flag.POSSIBLY_HYBRID] if level == WEAK else []


def _check_title(posting: Posting, include: re.Pattern | None, exclude: re.Pattern | None) -> None:
    if exclude and (hit := exclude.search(posting.title)):
        raise _Dropped("title", f"title contains excluded phrase {_clip(hit.group(0))!r}")
    if include and not include.search(posting.title):
        raise _Dropped("title", "title matches none of include_any")


def _check_description(posting: Posting, exclude: re.Pattern | None) -> None:
    if exclude and (hit := exclude.search(posting.description)):
        raise _Dropped("description", f"description contains {_clip(hit.group(0))!r}")


def _clip(text: str) -> str:
    return text if len(text) <= _REASON_TEXT_LIMIT else text[: _REASON_TEXT_LIMIT - 1] + "…"
