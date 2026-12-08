"""Check what each watched board would give against the filters; changes nothing (ADR 0019)."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

import requests

from jobscouter.config import Filters
from jobscouter.filters import apply_filters, wanted_check
from jobscouter.find import SOURCES
from jobscouter.formatting import plain_line
from jobscouter.paytext import with_text_pay
from jobscouter.sources import BoardNotFound, SourceError, rippling, smartrecruiters, workday
from jobscouter.sources._fetch import RateLimited

MAX_TITLES = 5
LEAN_SOURCES = {
    workday.SOURCE: workday.fetch,
    smartrecruiters.SOURCE: smartrecruiters.fetch,
    rippling.SOURCE: rippling.fetch,
}


@dataclass
class Scouted:
    source: str
    board: str
    jobs: int = 0
    titles: list[str] = field(default_factory=list)
    matches: int = 0
    drops: Counter[str] = field(default_factory=Counter)
    problem: str = ""
    rate_limited: bool = False

    @property
    def name(self) -> str:
        return f"{self.source}:{self.board}"


def scout(
    boards: Sequence[tuple[str, str]], filters: Filters, session: requests.Session
) -> list[Scouted]:
    results = []
    limited: set[str] = set()
    for source, board in boards:
        if source in limited:
            results.append(Scouted(source, board, problem=f"skipped after a {source} rate limit"))
            continue
        result = _scout_one(source, board, filters, session)
        if result.rate_limited:
            limited.add(source)
        results.append(result)
    return results


def render(results: Sequence[Scouted]) -> str:
    lines = ["## jobscouter scout", ""]
    if not results:
        lines.append("No boards to check. Add boards to watchlist.yml, or use `add-link`.")
        return "\n".join(lines) + "\n"
    checked = [r for r in results if not r.problem]
    ranked = sorted(checked, key=lambda r: (-r.matches, -r.jobs))
    lines.append(f"- Boards checked: {len(checked)} of {len(results)}")
    lines.append(f"- Boards with no matches: {sum(1 for r in checked if not r.matches)}")
    lines += ["", "### Boards", ""]
    for r in ranked:
        lines.append(f"- {_summary(r)}")
        lines += [f"  - {title}" for title in r.titles]
    problems = [r for r in results if r.problem]
    if problems:
        lines += ["", "### Not checked", ""]
        lines += [f"- {r.name}: {r.problem}" for r in problems]
    return "\n".join(lines) + "\n"


def _scout_one(source: str, board: str, filters: Filters, session: requests.Session) -> Scouted:
    result = Scouted(source, board)
    try:
        if source in LEAN_SOURCES:
            postings = LEAN_SOURCES[source](board, session=session, wanted=wanted_check(filters))
        else:
            postings = SOURCES[source](board, session=session)
    except BoardNotFound:
        result.problem = "no longer exists (the company may have moved)"
        return result
    except RateLimited as exc:
        result.problem = f"couldn't check ({plain_line(str(exc))})"
        result.rate_limited = True
        return result
    except SourceError as exc:
        result.problem = f"couldn't check ({plain_line(str(exc))})"
        return result
    outcome = apply_filters([with_text_pay(p) for p in postings], filters, set())
    result.jobs = len(postings)
    result.matches = len(outcome.kept)
    result.titles = [plain_line(m.posting.title) for m in outcome.kept[:MAX_TITLES]]
    result.drops = Counter(d.rule for d in outcome.dropped)
    return result


def _summary(r: Scouted) -> str:
    text = f"{r.name}: {r.jobs} jobs, {r.matches} match"
    if r.drops:
        text += "; dropped: " + ", ".join(f"{rule} {n}" for rule, n in r.drops.most_common())
    if r.matches > MAX_TITLES:
        text += f"; first {MAX_TITLES} shown"
    return text
