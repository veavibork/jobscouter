"""Check candidate boards against the user's filters; changes nothing (ADR 0019)."""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field

import requests

from jobscouter.boards import NEW, QUIET
from jobscouter.config import Filters
from jobscouter.filters import apply_filters
from jobscouter.find import SOURCES
from jobscouter.formatting import plain_line
from jobscouter.paytext import with_text_pay
from jobscouter.sources import BoardNotFound, SourceError

MAX_TITLES = 5


@dataclass
class Scouted:
    source: str
    board: str
    company: str
    jobs: int = 0
    titles: list[str] = field(default_factory=list)
    matches: int = 0
    drops: Counter[str] = field(default_factory=Counter)
    problem: str = ""

    @property
    def name(self) -> str:
        return f"{self.source}:{self.board}"


def pick(rows: Iterable[Mapping[str, str]], quiet: bool) -> list[Mapping[str, str]]:
    wanted = {NEW, QUIET} if quiet else {NEW}
    return [r for r in rows if r["status"] in wanted]


def scout(
    rows: Sequence[Mapping[str, str]],
    filters: Filters,
    watched: Set[tuple[str, str]],
    session: requests.Session,
) -> list[Scouted]:
    return [_scout_one(row, filters, watched, session) for row in rows]


def render(results: Sequence[Scouted]) -> str:
    lines = ["## jobscouter scout", ""]
    if not results:
        lines.append("No boards to check. Add some with `add-link`, or use --quiet.")
        return "\n".join(lines) + "\n"
    checked = [r for r in results if not r.problem]
    ranked = sorted(checked, key=lambda r: (-r.matches, -r.jobs))
    lines.append(f"- Boards checked: {len(checked)} of {len(results)}")
    lines.append(f"- Boards with matches: {sum(1 for r in checked if r.matches)}")
    lines += ["", "### Boards", ""]
    for r in ranked:
        lines.append(f"- {_summary(r)}")
        lines += [f"  - {title}" for title in r.titles]
    problems = [r for r in results if r.problem]
    if problems:
        lines += ["", "### Not checked", ""]
        lines += [f"- {r.name}: {r.problem}" for r in problems]
    picked: dict[str, list[str]] = {}
    for r in ranked:
        if r.matches:
            picked.setdefault(r.source, []).append(r.board)
    if picked:
        lines += ["", "### Lines for watchlist.yml", ""]
        lines += [f"{source}: [{', '.join(boards)}]" for source, boards in picked.items()]
        lines += [
            "",
            "scout changes nothing. Copy the boards you want into watchlist.yml, "
            "then set their status in boards.csv.",
        ]
    return "\n".join(lines) + "\n"


def _scout_one(
    row: Mapping[str, str],
    filters: Filters,
    watched: Set[tuple[str, str]],
    session: requests.Session,
) -> Scouted:
    result = Scouted(row["source"], row["board"], plain_line(row.get("company", ""), 80))
    if (result.source, result.board.lower()) in watched:
        result.problem = "already watched; set its status in boards.csv or delete the row"
        return result
    try:
        postings = SOURCES[result.source](result.board, session=session)
    except BoardNotFound:
        result.problem = "no longer exists (the company may have moved)"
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
    named = f" ({r.company})" if r.company and r.company.lower() != r.board.lower() else ""
    text = f"{r.name}{named}: {r.jobs} jobs, {r.matches} match"
    if r.drops:
        text += "; dropped: " + ", ".join(f"{rule} {n}" for rule, n in r.drops.most_common())
    if r.matches > MAX_TITLES:
        text += f"; first {MAX_TITLES} shown"
    return text
