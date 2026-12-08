"""The board list: candidate boards that aren't on the watchlist (ADR 0019)."""

import csv
import io
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from jobscouter.config import SLUG_PATTERN
from jobscouter.formatting import csv_safe

BOARDS_PATH = Path("boards.csv")
COLUMNS = ("source", "board", "company", "status", "reason", "found_via", "date")
NEW, QUIET, RULED_OUT = "new", "quiet", "ruled out"
STATUSES = (NEW, QUIET, RULED_OUT)
SOURCES = ("greenhouse", "lever", "ashby")
REQUIRED = ("source", "board", "status")


class BoardsError(Exception):
    """Raised when boards.csv can't be read or written."""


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

    def keys(self) -> set[tuple[str, str]]:
        return {(r["source"], r["board"].lower()) for r in self.rows}

    def add(self, rows: Iterable[Mapping[str, str]], found_via: str, today: str) -> int:
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        new = [dict(r) | {"found_via": found_via, "date": today} for r in rows]
        if not new:
            return 0
        if not self.path.is_file():
            writer.writerow(COLUMNS)
        for r in new:
            writer.writerow([csv_safe(r.get(c, "")) for c in COLUMNS])
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a+b") as f:
                f.seek(0, io.SEEK_END)
                if f.tell():
                    f.seek(-1, io.SEEK_END)
                    if f.read(1) not in (b"\n", b"\r"):
                        f.write(b"\n")
                f.write(out.getvalue().encode("utf-8"))
        except OSError as exc:
            raise BoardsError(f"{self.path.name}: can't write it ({exc})") from exc
        self.rows += new
        return len(new)


def _problem(cells: Mapping[str, str]) -> str:
    if cells.get("source") not in SOURCES:
        return f"unknown source {cells.get('source', '')[:40]!r} (use {', '.join(SOURCES)})"
    if not re.fullmatch(SLUG_PATTERN, cells.get("board", "")):
        return "board name missing or not valid"
    if cells.get("status") not in STATUSES:
        return f"unknown status {cells.get('status', '')[:40]!r} (use {', '.join(STATUSES)})"
    return ""
