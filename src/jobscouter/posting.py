"""The one shape every source maps to."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

_CURRENCY = re.compile(r"^[A-Z]{3}$")
_SOURCE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_SOURCE_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class PayInterval(StrEnum):
    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


@dataclass(frozen=True, slots=True)
class Pay:
    min: float | None
    max: float | None
    currency: str
    interval: PayInterval
    label: str = ""
    interval_guessed: bool = False

    def __post_init__(self) -> None:
        if not _CURRENCY.match(self.currency):
            raise ValueError("Pay currency must be a 3-letter uppercase code like USD")
        if self.min is None and self.max is None:
            raise ValueError("Pay needs at least one of min or max")
        for value in (self.min, self.max):
            if value is not None and value < 0:
                raise ValueError("Pay values cannot be negative")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("Pay min cannot be greater than max")


@dataclass(frozen=True, slots=True)
class Posting:
    source: str
    source_id: str
    company: str
    title: str
    url: str
    location: str
    remote: bool | None
    description: str
    pay: tuple[Pay, ...] = ()
    company_url: str = ""
    country: str = ""  # ISO 3166-1 alpha-2, when the source gives one.
    posted: str = ""  # UTC date the board says it was published, YYYY-MM-DD.

    def __post_init__(self) -> None:
        for name in ("source", "source_id", "company", "title", "url"):
            if not getattr(self, name).strip():
                raise ValueError(f"Posting.{name} cannot be empty")
        if not _SOURCE.fullmatch(self.source):
            raise ValueError("Posting.source must be lowercase letters, digits, - or _")
        if not _SOURCE_ID.fullmatch(self.source_id):
            raise ValueError("Posting.source_id must be 1-128 of A-Z a-z 0-9 . _ -")
        if not self.url.startswith("https://"):
            raise ValueError("Posting.url must be an https:// link")
        if self.company_url and not self.company_url.startswith("https://"):
            raise ValueError("Posting.company_url must be an https:// link")
        if self.country and not _COUNTRY.fullmatch(self.country):
            raise ValueError("Posting.country must be a 2-letter uppercase code like US")
        if self.posted and not _is_iso_date(self.posted):
            raise ValueError("Posting.posted must be a YYYY-MM-DD date")
        pay = tuple(self.pay) if isinstance(self.pay, Iterable) else (self.pay,)
        if not all(isinstance(p, Pay) for p in pay):
            raise TypeError("Posting.pay must contain only Pay objects")
        object.__setattr__(self, "pay", pay)

    @property
    def uid(self) -> str:
        # Stable key for state files.
        return f"{self.source}:{self.source_id}"


def _is_iso_date(value: str) -> bool:
    if not _ISO_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True
