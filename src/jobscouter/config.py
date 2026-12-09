"""Load and validate the user's YAML config."""

from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

FILTERS_FILE = "filters.yml"
WATCHLIST_FILE = "watchlist.yml"

OBSOLETE_KEYS = {FILTERS_FILE: ("digest",)}
SLUG_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"

Slug = Annotated[str, StringConstraints(pattern=SLUG_PATTERN)]
# company.wdN/site, for example acme.wd5/External_Careers (ADR 0021).
WORKDAY_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}\.wd[0-9]{1,3}/[A-Za-z0-9_-]{1,100}$"
WorkdayBoard = Annotated[str, StringConstraints(pattern=WORKDAY_PATTERN)]
ModelName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9._\[\]-]{0,99}$")]
UserAgent = Annotated[str, StringConstraints(pattern=r"^[\x20-\x7E]{1,300}$")]
Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
US_ONLY = "jobscouter supports US only (see docs/adr/0004-us-only.md, ADR 0004)"


def _us_only(allowed: str):
    def check(value: str) -> str:
        if value != allowed:
            raise ValueError(f"{value!r} is not supported; {US_ONLY}")
        return value

    return AfterValidator(check)


Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$"), _us_only("USD")]
CountryCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$"), _us_only("US")]


class ConfigError(Exception):
    """Raised when a config file is missing or invalid."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SalaryRule(_Strict):
    require_listed: bool = True
    currency: Currency = "USD"
    min_annual: int = Field(default=0, ge=0)


class LocationRule(_Strict):
    remote_only: bool = False
    countries: list[CountryCode] = Field(default_factory=list)


class TitleRule(_Strict):
    include_any: list[Phrase] = Field(default_factory=list)
    exclude_any: list[Phrase] = Field(default_factory=list)


class DescriptionRule(_Strict):
    exclude_any: list[Phrase] = Field(default_factory=list)


class AiPass(_Strict):
    enabled: bool = False
    provider: Literal["claude-code"] = "claude-code"
    model: ModelName | None = None
    question: Phrase = "Based on the profile, should this person apply?"


class Filters(_Strict):
    salary: SalaryRule = Field(default_factory=SalaryRule)
    location: LocationRule = Field(default_factory=LocationRule)
    titles: TitleRule = Field(default_factory=TitleRule)
    description: DescriptionRule = Field(default_factory=DescriptionRule)
    ai_pass: AiPass = Field(default_factory=AiPass)


class Watchlist(_Strict):
    greenhouse: list[Slug] = Field(default_factory=list)
    lever: list[Slug] = Field(default_factory=list)
    ashby: list[Slug] = Field(default_factory=list)
    cargo: bool = False
    workday: list[WorkdayBoard] = Field(default_factory=list)
    smartrecruiters: list[Slug] = Field(default_factory=list)
    rippling: list[Slug] = Field(default_factory=list)
    kaggle: bool = False
    use_smartrecruiters: bool = False
    workday_user_agent: UserAgent | None = None


class Config(_Strict):
    filters: Filters
    watchlist: Watchlist
    notes: list[str] = Field(default_factory=list)


def _read_yaml(path: Path) -> dict:
    if not path.is_file():
        raise ConfigError(f"{path.name}: file not found at {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name}: not valid YAML ({exc})") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name}: top level must be a mapping of keys to values")
    return data


def _format_errors(filename: str, exc: ValidationError) -> str:
    lines = [f"{filename}: {exc.error_count()} problem(s)"]
    for err in exc.errors():
        where = ".".join(str(part) for part in err["loc"]) or "(top level)"
        lines.append(f"  - {where}: {err['msg']}")
    return "\n".join(lines)


def _validate[M: BaseModel](model: type[M], path: Path, notes: list[str] | None = None) -> M:
    data = _read_yaml(path)
    for key in OBSOLETE_KEYS.get(path.name, ()):
        if data.pop(key, None) is not None and notes is not None:
            notes.append(f"{path.name}: the {key} section is no longer used; you can delete it")
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_format_errors(path.name, exc)) from None


def load_watchlist(config_dir: Path) -> Watchlist:
    return _validate(Watchlist, config_dir / WATCHLIST_FILE)


def load_config(config_dir: Path) -> Config:
    notes: list[str] = []
    filters = _validate(Filters, config_dir / FILTERS_FILE, notes)
    watchlist = _validate(Watchlist, config_dir / WATCHLIST_FILE, notes)
    return Config(filters=filters, watchlist=watchlist, notes=notes)
