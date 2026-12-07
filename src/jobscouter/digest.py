"""Render the daily Issue, read the user's ticked boxes back, and write the results CSV."""

import csv
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

from jobscouter.filters import Flag, Match
from jobscouter.location import classify_us_location
from jobscouter.posting import Pay, PayInterval, Posting

DIGEST_MARKER = "<!-- jobscouter:digest v1 -->"
TITLE_PREFIX = "jobscouter: "
MAX_BODY_CHARS = 60_000
MAX_RANGES_SHOWN = 3
CSV_FIELDS = [
    "uid", "title", "company", "pay", "best_annual", "location", "posted", "source", "url", "flags",
]  # fmt: skip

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
_BOX = re.compile(
    r"^[ \t]*[-*][ \t]+\[([ xX])\][ \t]+(applied|skip)[ \t]+"
    r"<!-- jobscouter:(applied|skip):([a-z][a-z0-9_-]{0,31}:[A-Za-z0-9._-]{1,128}) -->"
    r"(?:[ \t][^\n]*)?$",
    re.MULTILINE,
)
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
    matches: Sequence[Match], today: str, attention: Sequence[dict[str, Any]], max_items: int
) -> tuple[str, str]:
    ordered = _ordered(matches)
    title = f"{TITLE_PREFIX}{len(ordered)} new ({today})"
    head = [
        DIGEST_MARKER,
        f"**{len(ordered)} new postings** on {today}. Tick **applied** or **skip** under each "
        "one. The next run saves your choices to `state/decisions.json` and closes this issue.",
        "",
    ]
    if attention:
        head += ["## Needs your attention", ""]
        head += [_attention_line(n) for n in attention]
        head.append("")
    head += ["## Postings", ""]
    body = "\n".join(head)
    reserve = 200
    shown = 0
    for i, m in enumerate(ordered[:max_items], start=1):
        block = _item_block(i, m)
        if len(body) + len(block) + reserve > MAX_BODY_CHARS:
            break
        body += block
        shown += 1
    if (more := len(ordered) - shown) > 0:
        body += f"_…and {more} more in `results/latest.csv`._\n"
    return title, body


def parse_checks(body: str) -> dict[str, set[str]]:
    ticked: dict[str, set[str]] = {}
    for mark, label, kind, uid in _BOX.findall(body.replace("\r\n", "\n")):
        if label != kind or mark == " ":
            continue
        ticked.setdefault(uid, set()).add("skipped" if kind == "skip" else "applied")
    return ticked


def write_csv(matches: Iterable[Match], path: Path) -> None:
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
            }
            writer.writerow({k: _csv_safe(v) for k, v in row.items()})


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


def _attention_line(note: dict[str, Any]) -> str:
    title = escape_md(str(note.get("title", "")))
    message = escape_md(str(note.get("message", "")), 400)
    return f"- **{title}**: {message}"


def _item_block(i: int, m: Match) -> str:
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
    return (
        f"- [ ] applied <!-- jobscouter:applied:{p.uid} --> · {title} · {company}\n"
        f"- [ ] skip <!-- jobscouter:skip:{p.uid} --> · {second}\n\n"
    )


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


def _csv_safe(value: str) -> str:
    return "'" + value if value.startswith(_FORMULA_START) else value
