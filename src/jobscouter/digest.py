"""Render the run's markdown digest and write the results CSV."""

import csv
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from urllib.parse import quote

from jobscouter.aipass import Verdict
from jobscouter.filters import Flag, Match
from jobscouter.location import classify_us_location
from jobscouter.posting import Pay, PayInterval, Posting

TITLE_PREFIX = "jobscouter: "
MAX_RANGES_SHOWN = 3
CSV_FIELDS = [
    "uid", "title", "company", "pay", "best_annual", "location", "posted", "source", "url", "flags",
    "ai_label", "ai_reason",
]  # fmt: skip
SKIP_LABEL = "probably skip"

_WJ = "⁠"
_PUNCT = re.compile(r"""([\\`*_{}\[\]()#+\-.!|<>~@:&"'=$%^?,;/])""")
_BREAK_AFTER = re.compile(r"([@#:/.\-])")
_WHITESPACE = re.compile(r"\s+")
_URL_SAFE = ":/?&=%#+,;~@!$*-._"
_UNIT = {
    PayInterval.HOUR: "hr",
    PayInterval.DAY: "day",
    PayInterval.WEEK: "wk",
    PayInterval.MONTH: "mo",
    PayInterval.YEAR: "yr",
}
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_VERDICT = {True: "US", False: "outside US", None: "location unclear"}


def escape_md(text: str, limit: int = 200) -> str:
    flat = _WHITESPACE.sub(" ", text).strip()
    if len(flat) > limit:
        flat = flat[: limit - 1] + "…"
    escaped = _PUNCT.sub(r"\\\1", flat)
    return _BREAK_AFTER.sub(lambda m: m.group(1) + _WJ, escaped)


def format_pay(posting: Posting, currency: str = "USD") -> str:
    if not posting.pay:
        return "not listed"
    ranges = [p for p in posting.pay if p.currency == currency]
    if not ranges:
        return f"not listed in {currency}"
    parts = [_format_range(p) for p in ranges[:MAX_RANGES_SHOWN]]
    extra = len(ranges) - MAX_RANGES_SHOWN
    return "; ".join(parts) + (f"; +{extra} more" if extra > 0 else "")


def render(
    matches: Sequence[Match],
    today: str,
    max_items: int,
    gone: Sequence[tuple[Posting, str | None]] = (),
    verdicts: Mapping[str, Verdict] | None = None,
) -> str:
    verdicts = verdicts or {}
    ordered = _ordered(matches)
    skip = [m for m in ordered if _verdict_label(m, verdicts) == SKIP_LABEL]
    rest = [m for m in ordered if _verdict_label(m, verdicts) != SKIP_LABEL]
    rest_shown = rest[:max_items]
    skip_shown = skip[: max_items - len(rest_shown)]
    lines = [
        f"# {TITLE_PREFIX}{len(ordered)} new ({today})",
        "",
        f"**{len(ordered)} new postings** on {today}, best pay first.",
        "",
    ]
    lines += [_item_block(i, m, verdicts) for i, m in enumerate(rest_shown, start=1)]
    if skip_shown:
        lines += ["## Probably skip (AI)", ""]
        start = len(rest_shown) + 1
        lines += [_item_block(i, m, verdicts) for i, m in enumerate(skip_shown, start=start)]
    if (more := len(ordered) - len(rest_shown) - len(skip_shown)) > 0:
        lines.append(f"_…and {more} more in `latest.csv`._")
    if gone:
        lines += ["", "## Gone from boards", ""]
        lines += [_gone_line(p, action) for p, action in gone]
    return "\n".join(lines) + "\n"


def write_csv(
    matches: Iterable[Match], path: Path, verdicts: Mapping[str, Verdict] | None = None
) -> None:
    verdicts = verdicts or {}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for m in _ordered(list(matches)):
            p = m.posting
            row = {
                "uid": p.uid,
                "title": p.title,
                "company": p.company,
                "pay": format_pay(p),
                "best_annual": "" if m.best_annual is None else f"{m.best_annual:.0f}",
                "location": p.location,
                "posted": p.posted,
                "source": p.source,
                "url": p.url,
                "flags": "; ".join(f.value for f in m.flags),
                "ai_label": verdicts[p.uid].label if p.uid in verdicts else "",
                "ai_reason": verdicts[p.uid].reason if p.uid in verdicts else "",
            }
            writer.writerow({k: csv_safe(v) for k, v in row.items()})


def _ordered(matches: Sequence[Match]) -> list[Match]:
    return sorted(
        matches,
        key=lambda m: (
            m.best_annual is None,
            -(m.best_annual or 0),
            m.posting.company.lower(),
            m.posting.title.lower(),
        ),
    )


def _verdict_label(m: Match, verdicts: Mapping[str, Verdict]) -> str:
    verdict = verdicts.get(m.posting.uid)
    return verdict.label if verdict else ""


def _item_block(i: int, m: Match, verdicts: Mapping[str, Verdict]) -> str:
    p = m.posting
    title = f"**{i}. [{escape_md(p.title)}]({_link(p.url)})**"
    company = escape_md(p.company, 100)
    if p.company_url:
        company = f"[{company}]({_link(p.company_url)})"
    pay = format_pay(p)
    details = [
        pay if pay[0] == "$" else f"pay {pay}",
        p.location or "location not given",
        _VERDICT[classify_us_location(p.location, p.country)],
    ]
    if Flag.PAY_INTERVAL_GUESSED in m.flags:
        details.append("pay interval unclear")
    second = " · ".join(escape_md(d, 300) for d in details)
    verdict = verdicts.get(p.uid)
    if verdict:
        second += "  \n" + escape_md(f"AI: {verdict.label}. {verdict.reason}", 300)
    return f"{title} · {company}  \n{second}\n"


def _gone_line(p: Posting, action: str | None) -> str:
    title = f"[{escape_md(p.title)}]({_link(p.url)})"
    status = escape_md(f"your action: {action or 'not recognized'}")
    return f"- {title} · {escape_md(p.company, 100)} · {status}"


def _link(url: str) -> str:
    return quote(url, safe=_URL_SAFE)


def _format_range(pay: Pay) -> str:
    unit = _UNIT[pay.interval]
    if pay.min is not None and pay.max is not None:
        amount = _money(pay.min) if pay.min == pay.max else f"{_money(pay.min)}–{_money(pay.max)}"
    elif pay.max is not None:
        amount = f"up to {_money(pay.max)}"
    else:
        amount = f"from {_money(pay.min)}"
    return f"{amount}/{unit}" + (f" ({pay.label})" if pay.label else "")


def _money(value: float) -> str:
    return f"${value:,.0f}" if float(value).is_integer() else f"${value:,.2f}"


def csv_safe(value: str) -> str:
    return "'" + value if value.startswith(_FORMULA_START) else value
