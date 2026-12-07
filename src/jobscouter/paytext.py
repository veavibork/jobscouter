"""Find USD pay ranges written in a posting's description text."""

import dataclasses
import re

from jobscouter.posting import Pay, PayInterval, Posting

TEXT_LABEL = "from description"
MAX_RANGES = 10
MAX_AMOUNTS_CHECKED = 200
HOURLY_GUESS_BELOW = 1000
SALARY_SIZED = 10_000
PLAUSIBLE = {
    PayInterval.HOUR: (7, 2_000),
    PayInterval.DAY: (50, 20_000),
    PayInterval.WEEK: (200, 50_000),
    PayInterval.MONTH: (800, 250_000),
    PayInterval.YEAR: (10_000, 5_000_000),
}

_NUM = r"\d{1,3}(?:,\d{3})+|\d{1,9}"
_K = r"[kK](?![a-z])"
_MID_UNIT = (
    r"(?i:(?:\s*USD)?(?:\s*(?:/\s*(?:hr|hour|yr|year|wk|week|mo|month)s?\.?"
    r"|(?:per|an|a)\s+(?:hour|year|annum|week|month)|hourly|annually|yearly|weekly|monthly))?"
    r"(?:\s*USD)?)"
)
_SECOND = rf"(?P<b>{_NUM})(?P<bd>\.\d{{1,2}})?(?P<bk>{_K})?(?![\d%])"
_DOLLAR = re.compile(
    rf"\$\s?(?P<a>{_NUM})(?P<ad>\.\d{{1,2}})?(?![\d,]\d)(?P<ak>{_K})?"
    rf"(?:{_MID_UNIT}\s*(?:[-‐–—]{{1,2}}|\bto\b|\band\b)\s*(?:\$\s?)?{_SECOND})?"
)
_BARE = re.compile(
    rf"(?<![\w$#.,/-])(?P<a>{_NUM})(?P<ad>\.\d{{1,2}})?(?![\d,]\d)(?P<ak>{_K})?"
    rf"(?:{_MID_UNIT}\s*(?:[-‐–—]{{1,2}}|\bto\b)\s*{_SECOND})?"
    r"(?P<usd>\s*USD\b)?"
)
_UNITS = [
    (PayInterval.HOUR, r"/\s*h(?:ou)?rs?\b|\bper\s+hour\b|\ban\s+hour\b|\bhourly\b"),
    (
        PayInterval.YEAR,
        r"/\s*y(?:ea)?rs?\b|\bper\s+(?:year|annum)\b|\ba\s+year\b|\bannual(?:ly)?\b|\byearly\b",
    ),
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
    r"401k|401|retirement|savings|spend|quota|fertility|adoption|childcare|worth|"
    r"deals?|valued|value)$"
)
_NOT_AMOUNT_AFTER = re.compile(
    r"^\s*(?:%|(?:hours?|hrs?|years?|yrs?|days?|weeks?|months?|minutes?|percent|employees|"
    r"people|members|lbs|pounds|miles|states|locations|positions|students|patients|beds|"
    r"units|sq|square|feet|ft)\b)",
    re.I,
)
_GLUED = re.compile(r"(?<=[a-z0-9)])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_CLAUSE_BREAK = re.compile(r"[;!?\n+(|•·*]|\.(?=\s|$)")
_NEXT_BREAK = re.compile(r"[.,;:!?\n+(|•·*)]|\b(?:and|with|plus|or)\b", re.I)
_PHRASE_BREAK = re.compile(r"\b(?:and|with|plus|or|including)\b", re.I)
_WORD = re.compile(r"[a-z0-9][a-z0-9-]*")
_UP_TO = re.compile(r"\b(?:up\s+to|max\w*(?:\s+of)?|as\s+much\s+as)\b[^$\d]{0,20}$", re.I)
_FROM = re.compile(r"\b(?:start\w*|from|min\w*(?:\s+of)?|at\s+least)\b[^$\d]{0,20}$", re.I)


@dataclasses.dataclass(frozen=True, slots=True)
class _Context:
    before: str
    clause: str
    after: str
    after_clause: str


def find_pay(text: str) -> tuple[Pay, ...]:
    text = text or ""
    candidates: list[tuple[int, Pay]] = []
    dollar_spans: list[tuple[int, int]] = []
    for checked, match in enumerate(_DOLLAR.finditer(text)):
        if checked == MAX_AMOUNTS_CHECKED:
            break
        dollar_spans.append(match.span())
        if (pay := _dollar_pay(match, _context(text, match))) is not None:
            candidates.append((match.start(), pay))
    for checked, match in enumerate(_BARE.finditer(text)):
        if checked == MAX_AMOUNTS_CHECKED:
            break
        if any(start <= match.start() < end for start, end in dollar_spans):
            continue
        if (pay := _bare_pay(match, _context(text, match))) is not None:
            candidates.append((match.start(), pay))
    candidates.sort(key=lambda c: c[0])
    found: dict[tuple, Pay] = {}
    for pay in _merge_min_max([pay for _, pay in candidates]):
        found.setdefault((pay.min, pay.max, pay.interval), pay)
        if len(found) == MAX_RANGES:
            break
    return tuple(found.values())


def with_text_pay(posting: Posting) -> Posting:
    if posting.pay:
        return posting
    found = find_pay(posting.description)
    return dataclasses.replace(posting, pay=found) if found else posting


def _context(text: str, match: re.Match) -> _Context:
    before = _GLUED.sub("\n", text[max(0, match.start() - 100) : match.start()])
    after = _GLUED.sub("\n", text[max(0, match.end() - 1) : match.end() + 50])[1:]
    first_clause = _CLAUSE_BREAK.split(after, maxsplit=1)[0]
    return _Context(
        before=before,
        clause=_CLAUSE_BREAK.split(before)[-1],
        after=after,
        after_clause=_PHRASE_BREAK.split(first_clause, maxsplit=1)[0],
    )


def _dollar_pay(match: re.Match, ctx: _Context) -> Pay | None:
    if _mentions_not_pay(ctx):
        return None
    low, high = _values(match)
    if high is not None and low > high:
        high = None
    stated = _unit(match.group(0) + ctx.after_clause, first=True)
    nearby = _unit(ctx.clause[-25:], first=False)
    has_signal = stated or nearby or _PAY_WORDS.search(ctx.before)
    if not has_signal and not _salary_sized(match, low, high):
        return None
    is_range = high is not None
    low, high = _one_sided(low, high, ctx.clause)
    readings = [(stated, False)] if stated else []
    readings += [(nearby, False)] if nearby and not stated else []
    guess = _guess(low, high)
    if _may_guess(stated, guess, is_range):
        readings.append((guess, True))
    return _first_plausible(low, high, readings)


def _may_guess(stated: PayInterval | None, guess: PayInterval, is_range: bool) -> bool:
    if guess is not PayInterval.HOUR:
        return True
    if stated is PayInterval.MONTH:
        return False
    return stated is not PayInterval.YEAR or is_range


def _bare_pay(match: re.Match, ctx: _Context) -> Pay | None:
    if match["a"] in ("401", "403") and match["ak"]:
        return None
    if _NOT_AMOUNT_AFTER.match(ctx.after) or _mentions_not_pay(ctx):
        return None
    if not _PAY_WORDS.search(ctx.clause):
        return None
    low, high = _values(match)
    if high is not None and low > high:
        return None
    stated = _unit(match.group(0) + ctx.after_clause, first=True)
    usd = match["usd"] or "USD" in match.group(0) or ctx.after.lstrip().startswith("USD")
    k = match["ak"] or match["bk"]
    sized = high is not None and low >= SALARY_SIZED
    if not (stated or usd or k or sized):
        return None
    low, high = _one_sided(low, high, ctx.clause)
    interval = stated or _unit(ctx.clause[-25:], first=False)
    readings = [(interval, False)] if interval else [(_guess(low, high), True)]
    return _first_plausible(low, high, readings)


def _salary_sized(match: re.Match, low: float, high: float | None) -> bool:
    if high is None:
        return bool(match["ak"]) and low >= SALARY_SIZED
    return low >= SALARY_SIZED and high <= PLAUSIBLE[PayInterval.YEAR][1]


def _one_sided(low: float, high: float | None, clause: str) -> tuple[float | None, float | None]:
    if high is not None:
        return low, high
    if _UP_TO.search(clause):
        return None, low
    if _FROM.search(clause):
        return low, None
    return low, low


def _guess(low: float | None, high: float | None) -> PayInterval:
    top = high if high is not None else low
    return PayInterval.HOUR if top < HOURLY_GUESS_BELOW else PayInterval.YEAR


def _first_plausible(
    low: float | None, high: float | None, readings: list[tuple[PayInterval, bool]]
) -> Pay | None:
    for interval, guessed in readings:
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


def _mentions_not_pay(ctx: _Context) -> bool:
    near_before = _WORD.findall(ctx.clause.lower())[-6:]
    near_after = _WORD.findall(_NEXT_BREAK.split(ctx.after, maxsplit=1)[0].lower())[:5]
    return any(_NOT_PAY.match(w) for w in near_before + near_after)


def _unit(window: str, first: bool) -> PayInterval | None:
    hits = list(_UNIT.finditer(window))
    if not hits:
        return None
    hit = hits[0] if first else hits[-1]
    return PayInterval(hit.lastgroup)
