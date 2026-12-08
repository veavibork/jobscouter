"""The ruled-out board list: boards the user decided not to watch (ADR 0019)."""

import csv
import io
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from jobscouter.config import SLUG_PATTERN, WORKDAY_PATTERN

BOARDS_PATH = Path("boards.csv")
COLUMNS = ("source", "board", "company", "status", "reason", "found_via", "date")
RULED_OUT = "ruled out"
SOURCES = ("greenhouse", "lever", "ashby", "workday", "smartrecruiters", "rippling")
REQUIRED = ("source", "board", "status")


class BoardsError(Exception):
    """Raised when boards.csv can't be read."""


@dataclass
class BoardList:
    path: Path
    rows: list[dict[str, str]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "BoardList":
        boards = cls(path)
        if not path.is_file():
            return boards
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise BoardsError(f"{path.name}: can't read it ({exc})") from exc
        reader = csv.DictReader(io.StringIO(text))
        missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
        if missing:
            raise BoardsError(f"{path.name}: missing column(s) {', '.join(missing)}")
        for line, raw in enumerate(reader, start=2):
            cells = {k: (v or "").strip() for k, v in raw.items() if k}
            problem = _problem(cells)
            if problem:
                boards.problems.append(f"{path.name} line {line}: {problem}; skipped")
            else:
                boards.rows.append(cells)
        return boards

    def ruled_out(self) -> dict[tuple[str, str], str]:
        return {(r["source"], r["board"].lower()): r.get("reason", "") for r in self.rows}


def _problem(cells: Mapping[str, str]) -> str:
    if cells.get("source") not in SOURCES:
        return f"unknown source {cells.get('source', '')[:40]!r} (use {', '.join(SOURCES)})"
    pattern = WORKDAY_PATTERN if cells.get("source") == "workday" else SLUG_PATTERN
    if not re.fullmatch(pattern, cells.get("board", "")):
        return "board name missing or not valid"
    status = cells.get("status", "")
    if status in ("new", "quiet"):
        return f"status {status!r} is no longer used; put boards to watch in watchlist.yml"
    if status != RULED_OUT:
        return f"unknown status {status[:40]!r} (use {RULED_OUT!r})"
    return ""
