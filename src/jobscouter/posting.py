"""The one shape every source maps to."""

from dataclasses import dataclass
from enum import StrEnum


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

    def __post_init__(self) -> None:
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
    pay: Pay | None = None

    def __post_init__(self) -> None:
        for name in ("source", "source_id", "company", "title", "url"):
            if not getattr(self, name).strip():
                raise ValueError(f"Posting.{name} cannot be empty")
        if not self.url.startswith("https://"):
            raise ValueError("Posting.url must be an https:// link")

    @property
    def uid(self) -> str:
        # Stable key for state files.
        return f"{self.source}:{self.source_id}"
