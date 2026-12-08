"""Turn posting data into plain text for the viewer, decisions.csv and the terminal."""

import re
import unicodedata

from jobscouter.posting import Pay, PayInterval, Posting

MAX_RANGES_SHOWN = 3
_UNIT = {
    PayInterval.HOUR: "hr",
    PayInterval.DAY: "day",
    PayInterval.WEEK: "wk",
    PayInterval.MONTH: "mo",
    PayInterval.YEAR: "yr",
}
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_WHITESPACE = re.compile(r"\s+")


def format_pay(posting: Posting, currency: str = "USD") -> str:
    if not posting.pay:
        return "not listed"
    ranges = [p for p in posting.pay if p.currency == currency]
    if not ranges:
        return f"not listed in {currency}"
    parts = [format_range(p) for p in ranges[:MAX_RANGES_SHOWN]]
    extra = len(ranges) - MAX_RANGES_SHOWN
    return "; ".join(parts) + (f"; +{extra} more" if extra > 0 else "")


def csv_safe(value: str) -> str:
    return "'" + value if value.startswith(_FORMULA_START) else value


def plain_line(text: str, limit: int = 200) -> str:
    flat = _WHITESPACE.sub(" ", text)
    printable = "".join(c for c in flat if not unicodedata.category(c).startswith("C"))
    printable = _WHITESPACE.sub(" ", printable).strip()
    return printable if len(printable) <= limit else printable[: limit - 1] + "…"


def format_range(pay: Pay, with_label: bool = True) -> str:
    unit = _UNIT[pay.interval]
    if pay.min is not None and pay.max is not None:
        amount = _money(pay.min) if pay.min == pay.max else f"{_money(pay.min)}–{_money(pay.max)}"
    elif pay.max is not None:
        amount = f"up to {_money(pay.max)}"
    else:
        amount = f"from {_money(pay.min)}"
    return f"{amount}/{unit}" + (f" ({pay.label})" if pay.label and with_label else "")


def _money(value: float) -> str:
    return f"${value:,.0f}" if float(value).is_integer() else f"${value:,.2f}"
