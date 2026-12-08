"""Decide whether a free-text job location is in the US."""

import re
from functools import cache

import pycountry

_US_NAMES = ["united states", "united states of america"]
_US_METROS = [
    "san francisco", "sf", "bay area", "silicon valley", "nyc", "new york city", "seattle",
    "chicago", "boston", "austin", "los angeles", "denver", "atlanta", "miami", "dallas",
    "houston", "san diego", "san jose", "portland", "philadelphia", "washington dc", "dc",
]  # fmt: skip
_US_CODES = [r"USA", r"US", r"U\.S\.A\.?", r"U\.S\.?"]
_FOREIGN_ALIASES = [
    "uk", "england", "scotland", "wales", "northern ireland", "great britain",
    "russia", "turkey", "korea", "emea", "apac", "latam", "europe", "asia",
    "middle east", "africa", "oceania", "uae", "ksa",
]  # fmt: skip
_US_ALONE = {"united states", "united states of america", "us", "usa", "u.s", "u.s.a"}
_REMOTE_WORDS = re.compile(r"remote|work[\s-]+(?:at|from)[\s-]+home", re.I)
_LIST_SEPARATOR = re.compile(r"\s*(?:[;|•·]|\s/\s)\s*")
_EDGE_BEFORE = r"(?<![A-Za-z0-9])"
_EDGE_AFTER = r"(?![A-Za-z0-9])"


def _alternation(words: list[str]) -> str:
    ordered = sorted({w.lower() for w in words if w}, key=len, reverse=True)
    return "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in ordered)


@cache
def _patterns() -> tuple[re.Pattern, re.Pattern, re.Pattern]:
    states = [s for s in pycountry.subdivisions.get(country_code="US") if s.type != "Outlying area"]
    us_words = _US_NAMES + _US_METROS + [s.name for s in states]
    us_names = re.compile(f"{_EDGE_BEFORE}(?:{_alternation(us_words)}){_EDGE_AFTER}", re.I)
    state_codes = "|".join(s.code.removeprefix("US-") for s in states)
    us_codes = re.compile(
        rf"{_EDGE_BEFORE}(?:{'|'.join(_US_CODES)}){_EDGE_AFTER}"
        rf"|(?:^|[,(•·|/-])\s*(?:{state_codes}){_EDGE_AFTER}"
    )
    foreign_words = list(_FOREIGN_ALIASES)
    for country in pycountry.countries:
        if country.alpha_2 == "US":
            continue
        for attr in ("name", "common_name", "official_name"):
            foreign_words.append(getattr(country, attr, "") or "")
    foreign = re.compile(f"{_EDGE_BEFORE}(?:{_alternation(foreign_words)}){_EDGE_AFTER}", re.I)
    return us_names, us_codes, foreign


def says_remote(location: str) -> bool:
    return bool(_REMOTE_WORDS.search(location))


def lists_us_alone(location: str) -> bool:
    # True when the US is the whole location or one item of a list, not part of an address.
    items = _LIST_SEPARATOR.split(location)
    return any(item.strip().lower().rstrip(".") in _US_ALONE for item in items)


def classify_us_location(location: str, country: str = "") -> bool | None:
    # True: names the US. False: names only other places. None: can't tell.
    us_names, us_codes, foreign = _patterns()
    if us_names.search(location) or us_codes.search(location):
        return True
    if foreign.search(location):
        return False
    return (country == "US") if country else None
