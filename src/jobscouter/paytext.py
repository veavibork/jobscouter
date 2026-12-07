"""Find USD pay ranges written in a posting's description text."""

import dataclasses
import re

from jobscouter.posting import Pay, PayInterval, Posting

TEXT_LABEL = "from description"
MAX_RANGES = 10
MAX_AMOUNTS_CHECKED = 200
HOURLY_GUESS_BELOW = 1000
PLAUSIBLE = {
    PayInterval.HOUR: (7, 2_000),
    PayInterval.DAY: (50, 20_000),
    PayInterval.WEEK: (200, 50_000),
    PayInterval.MONTH: (800, 250_000),
    PayInterval.YEAR: (10_000, 5_000_000),
}

_NUM = r"\d{1,3}(?:,\d{3})+|\d{1,9}"
_K = r"[kK](?![A-Za-z])"
_MID_UNIT = (
    r"(?i:(?:\s*USD)?(?:\s*(?:/\s*(?:hr|hour|yr|year|wk|week|mo|month)s?\.?"
    r"|(?:per|an|a)\s+(?:hour|year|annum|week|month)|hourly|annually|yearly|weekly|monthly))?"
    r"(?:\s*USD)?)"
)
_AMOUNT = re.compile(
    rf"\$\s?(?P<a>{_NUM})(?P<ad>\.\d{{1,2}})?(?![\d,]\d)(?P<ak>{_K})?"
    rf"(?:{_MID_UNIT}\s*(?:[-‐–—]{{1,2}}|\bto\b|\band\b)\s*"
    rf"(?:\$\s?)?(?P<b>{_NUM})(?P<bd>\.\d{{1,2}})?(?P<bk>{_K})?(?![\d%]))?"
)
_UNITS = [
    (PayInterval.HOUR, r"/\s*h(?:ou)?rs?\b|\bper\s+hour\b|\ban\s+hour\b|\bhourly\b"),
    (
        PayInterval.YEAR,
        r"/\s*y(?:ea)?rs?\b|\bper\s+(?:year|annum)\b|\ba\s+year\b|\bannual(?:ly)?\b|\byearly\b",
    ),  # noqa: E501
    (PayInterval.WEEK, r"/\s*w(?:ee)?ks?\b|\bper\s+week\b|\ba\s+week\b|\bweekly\b"),
    (PayInterval.MONTH, r"/\s*mo(?:nth)?s?\b|\bper\s+month\b|\ba\s+month\b|\bmonthly\b"),
    (PayInterval.DAY, r"/\s*day\b|\bper\s+day\b|\ba\s+day\b|\bdaily\b"),
]
_UNIT = re.compile("|".join(f"(?P<{i.value}>{p})" for i, p in _UNITS), re.I)
_PAY_WORDS = re.compile(
    r"\b(?:salary|salaries|pay|paid|compensation|wages?|rate|earn\w*|income|base|range|scale"
    r"|start(?:ing|s)\s+at|hiring\s+(?:min|max)\w*)\b",
    re.I,
)
_NOT_PAY = re.compile(
    r"^(?:bonus\w*|sign|signing|sign-on|signon|referral|relocation|stipends?|reimburs\w*|"
    r"tuition|allowance|budget|revenue|funding|raised|valuation|billion|million|trillion|"
    r"m|mm|b|bn|assets|aum|coverage|deductible|commissions?|ote|on-target|differential|"
    r"adjustment|diem|equity|stock|wellbeing|wellness|credit|discount|gift|award|prize|"
    r"401k|401|retirement|savings|spend|quota|fertility|adoption|childcare|worth)$"
)
_GLUED = re.compile(r"(?<=[a-z0-9)])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_CLAUSE_BREAK = re.compile(r"[;!?\n+(|•]|\.(?=\s|$)")
_NEXT_BREAK = re.compile(r"[.,;:!?\n+(|•)]|\b(?:and|with|plus|or)\b", re.I)
_PHRASE_BREAK = re.compile(r"\b(?:and|with|plus|or|including)\b", re.I)
_WORD = re.compile(r"[a-z0-9][a-z0-9-]*")
_UP_TO = re.compile(r"\b(?:up\s+to|max\w*(?:\s+of)?|as\s+much\s+as)\b[^$\d]{0,20}$", re.I)
_FROM = re.compile(r"\b(?:start\w*|from|min\w*(?:\s+of)?|at\s+least)\b[^$\d]{0,20}$", re.I)


def find_pay(text: str) -> tuple[Pay, ...]:
    candidates: list[Pay] = []
    for checked, match in enumerate(_AMOUNT.finditer(text or "")):
        if checked == MAX_AMOUNTS_CHECKED:
            break
        pay = _to_pay(text, match)
        if pay is not None:
            candidates.append(pay)
    found: dict[tuple, Pay] = {}
    for pay in _merge_min_max(candidates):
        found.setdefault((pay.min, pay.max, pay.interval), pay)
        if len(found) == MAX_RANGES:
            break
    return tuple(found.values())


def with_text_pay(posting: Posting) -> Posting:
    if posting.pay:
        return posting
    found = find_pay(posting.description)
    return dataclasses.replace(posting, pay=found) if found else posting


def _to_pay(text: str, match: re.Match) -> Pay | None:
    before = _GLUED.sub(" ", text[max(0, match.start() - 100) : match.start()])
    clause = _CLAUSE_BREAK.split(before)[-1]
    after = _GLUED.sub(" ", text[match.end() : match.end() + 50])
    after_clause = _PHRASE_BREAK.split(_CLAUSE_BREAK.split(after, maxsplit=1)[0], maxsplit=1)[0]
    if _mentions_not_pay(clause, after):
        return None
    stated = _unit(match.group(0) + after_clause, first=True)
    nearby = _unit(clause[-25:], first=False)
    if stated is None and nearby is None and not _PAY_WORDS.search(before):
        return None
    low, high = _values(match)
    if high is None:
        if _UP_TO.search(clause):
            low, high = None, low
        elif not _FROM.search(clause):
            high = low
    elif low > high:
        return None
    for interval, guessed in _readings(stated, nearby, high if high is not None else low):
        floor, ceiling = PLAUSIBLE[interval]
        if all(v is None or floor <= v <= ceiling for v in (low, high)):
            return Pay(
                min=low,
                max=high,
                currency="USD",
                interval=interval,
                label=TEXT_LABEL,
                interval_guessed=guessed,
            )
    return None


def _readings(stated, nearby, top: float) -> list[tuple[PayInterval, bool]]:
    if stated is not None:
        return [(stated, False)]
    guess = PayInterval.HOUR if top < HOURLY_GUESS_BELOW else PayInterval.YEAR
    return ([(nearby, False)] if nearby is not None else []) + [(guess, True)]


def _merge_min_max(candidates: list[Pay]) -> list[Pay]:
    merged: list[Pay] = []
    for pay in candidates:
        last = merged[-1] if merged else None
        if (
            last is not None
            and last.max is None
            and pay.min is None
            and last.interval == pay.interval
            and last.min <= pay.max
        ):
            merged[-1] = dataclasses.replace(
                last, max=pay.max, interval_guessed=last.interval_guessed and pay.interval_guessed
            )
        else:
            merged.append(pay)
    return merged


def _values(match: re.Match) -> tuple[float, float | None]:
    low = _number(match["a"], match["ad"], match["ak"])
    if match["b"] is None:
        return low, None
    high = _number(match["b"], match["bd"], match["bk"])
    if match["bk"] and not match["ak"] and low < HOURLY_GUESS_BELOW:
        low *= 1000
    return low, high


def _number(digits: str, decimals: str | None, k: str | None) -> float:
    value = float(digits.replace(",", "") + (decimals or ""))
    return value * 1000 if k else value


def _mentions_not_pay(clause: str, after: str) -> bool:
    near_before = _WORD.findall(clause.lower())[-6:]
    near_after = _WORD.findall(_NEXT_BREAK.split(after, maxsplit=1)[0].lower())[:5]
    return any(_NOT_PAY.match(w) for w in near_before + near_after)


def _unit(window: str, first: bool) -> PayInterval | None:
    hits = list(_UNIT.finditer(window))
    if not hits:
        return None
    hit = hits[0] if first else hits[-1]
    return PayInterval(hit.lastgroup)
