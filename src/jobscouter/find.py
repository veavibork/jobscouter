"""Find a company's public job board on Greenhouse, Lever or Ashby."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import requests

from jobscouter.config import SLUG_PATTERN
from jobscouter.posting import Posting
from jobscouter.sources import BoardNotFound, SourceError, ashby, greenhouse, lever

SOURCES: dict[str, Callable[..., list[Posting]]] = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
}
SOURCE_NAMES = "Greenhouse, Lever or Ashby"
_DOMAIN_ENDINGS = (".ai", ".io", ".com", ".co")
_WORD = re.compile(r"[a-z0-9]+")


@dataclass
class Found:
    name: str
    tried: list[str]
    boards: list[tuple[str, str, int, str]] = field(default_factory=list)
    empty: list[tuple[str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def guesses(name: str) -> list[str]:
    text = name.strip().lower()
    words = _WORD.findall(text)
    found = ["".join(words), "-".join(words)]
    for ending in _DOMAIN_ENDINGS:
        if text.endswith(ending):
            core = _WORD.findall(text[: -len(ending)])
            found += ["".join(core), "-".join(core)]
    return [g for g in dict.fromkeys(found) if g and re.fullmatch(SLUG_PATTERN, g)]


def find_boards(names: Sequence[str], session: requests.Session | None = None) -> list[Found]:
    http = session or requests.Session()
    return [_find(name, http) for name in names]


def render(results: Sequence[Found]) -> str:
    lines = ["## jobscouter find", ""]
    lines += [f"- {_describe(r)}" for r in results]
    picked = {source: [] for source in SOURCES}
    for r in results:
        for source, slug, _, _ in r.boards:
            picked[source].append(slug)
    block = [f"{source}: [{', '.join(slugs)}]" for source, slugs in picked.items() if slugs]
    if block:
        lines += ["", "### Lines for watchlist.yml", ""]
        lines += block
        lines += ["", "find changes nothing. Copy the lines you want into your watchlist.yml."]
    return "\n".join(lines) + "\n"


def _find(name: str, http: requests.Session) -> Found:
    result = Found(name=name.strip(), tried=guesses(name))
    for source, fetch in SOURCES.items():
        for slug in result.tried:
            try:
                jobs = fetch(slug, session=http)
            except BoardNotFound:
                continue
            except SourceError as exc:
                result.errors.append(str(exc))
                break
            if jobs:
                name = greenhouse.board_name(slug, http) if source == "greenhouse" else ""
                result.boards.append((source, slug, len(jobs), name))
                break
            result.empty.append((source, slug))
    return result


def _board(source: str, slug: str, count: int, name: str) -> str:
    named = f', board name "{name}"' if name else ""
    return f"{source}:{slug} ({count} jobs{named})"


def _describe(r: Found) -> str:
    if not r.tried:
        return f"{r.name}: can't make a board name from this"
    if r.boards:
        text = ", ".join(_board(*b) for b in r.boards)
    elif r.empty:
        boards = ", ".join(f"{source}:{slug}" for source, slug in r.empty)
        verb = "has a board" if len(r.empty) == 1 else "have boards"
        text = f"{boards} {verb} with 0 jobs (wrong name, or not hiring now)"
    elif r.errors:
        text = "couldn't check"
    else:
        text = f"not on {SOURCE_NAMES} (tried {', '.join(r.tried)})"
    if r.errors:
        text += f"; errors: {'; '.join(r.errors)}"
    return f"{r.name}: {text}"
