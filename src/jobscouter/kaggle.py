"""Find new job boards in the Kaggle job-listings dataset (ADR 0020)."""

import functools
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pycountry
import requests

from jobscouter import links
from jobscouter.config import Filters
from jobscouter.filters import phrase_matcher

DATASET = "chandranshbinjola/job-listings"
VIEW_URL = f"https://www.kaggle.com/api/v1/datasets/view/{DATASET}"
FILE_URL = f"https://www.kaggle.com/api/v1/datasets/download/{DATASET}/jobs.parquet"
STATE_PATH = Path("state") / "kaggle.json"
DOWNLOAD_PATH = Path("kaggle") / "jobs.parquet"
HEADERS = {"User-Agent": "jobscouter"}
TIMEOUT_SECONDS = 60
MAX_BYTES = 2_000_000_000
CHUNK_BYTES = 1 << 20
PROGRESS_EVERY_BYTES = 25_000_000
COLUMNS = ["url", "title", "remote", "country", "closed_at"]
BOARD_LINKS = (
    r"greenhouse\.io|jobs\.lever\.co|ashbyhq\.com|myworkdayjobs\.com|myworkdaysite\.com"
    r"|smartrecruiters\.com|ats\.rippling\.com"
)
# Links in this shape lead nowhere; their rows are made up.
FAKE_LINK = re.compile(r"/job/[0-9a-f]{12}/?$")
# Aggregators that post on a company board system.
SKIP_BOARDS = frozenset({("lever", "jobgether")})


class KaggleError(Exception):
    pass


class PyarrowMissing(KaggleError):
    pass


def latest_version(session: requests.Session) -> int:
    try:
        resp = session.get(VIEW_URL, headers=HEADERS, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise KaggleError(f"couldn't reach Kaggle ({type(exc).__name__})") from exc
    if not resp.ok:
        raise KaggleError(f"Kaggle dataset info: HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise KaggleError("Kaggle dataset info is not valid JSON") from exc
    version = data.get("currentVersionNumber") if isinstance(data, dict) else None
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise KaggleError("Kaggle dataset info has no version number")
    return version


def last_checked(home: Path) -> int | None:
    try:
        data = json.loads((home / STATE_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    version = data.get("version") if isinstance(data, dict) else None
    return version if isinstance(version, int) and not isinstance(version, bool) else None


def remember(home: Path, version: int) -> None:
    path = home / STATE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"version": version}) + "\n", encoding="utf-8")
    os.replace(temp, path)


def require_pyarrow() -> Any:
    try:
        import pyarrow.compute as pc
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise PyarrowMissing(
            'reading the Kaggle file needs pyarrow; install it with pip install -e ".[kaggle]"'
        ) from exc
    return pc, pq


def download(session: requests.Session, dest: Path, progress: Callable[[str], None]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".part")
    try:
        with session.get(FILE_URL, headers=HEADERS, timeout=TIMEOUT_SECONDS, stream=True) as resp:
            if not resp.ok:
                raise KaggleError(f"Kaggle download: HTTP {resp.status_code}")
            total = _content_length(resp)
            if total > MAX_BYTES:
                raise KaggleError(f"Kaggle file is {total // 1_000_000} MB, over the size limit")
            _save(resp, part, total, progress)
        os.replace(part, dest)
    except requests.RequestException as exc:
        raise KaggleError(f"Kaggle download failed ({type(exc).__name__})") from exc
    finally:
        part.unlink(missing_ok=True)


@dataclass(frozen=True)
class _Fit:
    include: re.Pattern | None
    exclude: re.Pattern | None
    remote_only: bool
    countries: frozenset[str]


def candidates(path: Path, filters: Filters) -> list[tuple[str, str]]:
    # Boards with an open posting that passes the title and location filters.
    pc, pq = require_pyarrow()
    fit = _Fit(
        phrase_matcher(filters.titles.include_any),
        phrase_matcher(filters.titles.exclude_any),
        filters.location.remote_only,
        frozenset(filters.location.countries),
    )
    found: dict[tuple[str, str], str] = {}
    try:
        with pq.ParquetFile(path) as parquet:
            missing = sorted(set(COLUMNS) - set(parquet.schema_arrow.names))
            if missing:
                raise KaggleError(f"couldn't read the Kaggle file (no column {', '.join(missing)})")
            for group in range(parquet.metadata.num_row_groups):
                table = parquet.read_row_group(group, columns=COLUMNS)
                urls = table.column("url")
                mask = pc.fill_null(pc.match_substring_regex(urls, BOARD_LINKS), False)
                for row in table.filter(mask).to_pylist():
                    link = _fitting_board(row, fit)
                    if link is not None:
                        found.setdefault((link.source, link.board.lower()), link.board)
    except (OSError, ValueError, KeyError) as exc:
        raise KaggleError(f"couldn't read the Kaggle file ({type(exc).__name__})") from exc
    return sorted((source, slug) for (source, _), slug in found.items())


def _fitting_board(row: dict, fit: _Fit) -> links.Link | None:
    url, title = row.get("url"), row.get("title")
    if not isinstance(url, str) or not isinstance(title, str) or FAKE_LINK.search(url):
        return None
    if row.get("closed_at") or (fit.remote_only and row.get("remote") is not True):
        return None
    if fit.countries and _country_code(row.get("country")) not in fit.countries:
        return None
    if fit.include is not None and not fit.include.search(title):
        return None
    if fit.exclude is not None and fit.exclude.search(title):
        return None
    link = links.classify(url)
    if link.kind != links.BOARD or (link.source, link.board.lower()) in SKIP_BOARDS:
        return None
    return link


@functools.cache
def _country_code(name: Any) -> str | None:
    if not isinstance(name, str) or not name.strip():
        return None
    try:
        return pycountry.countries.lookup(name.strip()).alpha_2
    except LookupError:
        return None


def _content_length(resp: requests.Response) -> int:
    try:
        return int(resp.headers.get("Content-Length", "0"))
    except ValueError:
        return 0


def _save(resp: requests.Response, part: Path, total: int, progress: Callable[[str], None]) -> None:
    size, shown = 0, 0
    of = f" of {total // 1_000_000}" if total else ""
    with part.open("wb") as out:
        for chunk in resp.iter_content(CHUNK_BYTES):
            size += len(chunk)
            if size > MAX_BYTES:
                raise KaggleError("Kaggle file is over the size limit")
            out.write(chunk)
            if size - shown >= PROGRESS_EVERY_BYTES:
                shown = size
                progress(f"downloading the Kaggle file: {size // 1_000_000}{of} MB")
