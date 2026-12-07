"""The one shape every source maps to."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

_CURRENCY = re.compile(r"^[A-Z]{3}$")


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

    def __post_init__(self) -> None:
        for name in ("source", "source_id", "company", "title", "url"):
            if not getattr(self, name).strip():
                raise ValueError(f"Posting.{name} cannot be empty")
        if not self.url.startswith("https://"):
            raise ValueError("Posting.url must be an https:// link")
        pay = tuple(self.pay) if isinstance(self.pay, Iterable) else (self.pay,)
        if not all(isinstance(p, Pay) for p in pay):
            raise TypeError("Posting.pay must contain only Pay objects")
        object.__setattr__(self, "pay", pay)

    @property
    def uid(self) -> str:
        # Stable key for state files.
        return f"{self.source}:{self.source_id}"
