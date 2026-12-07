"""The user's decisions file: one row per posting shown, with their action (ADR 0013)."""

import csv
import io
import os
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from jobscouter.aipass import Verdict
from jobscouter.digest import csv_safe
from jobscouter.posting import Posting

ACTIONS = (
    "open",
    "will apply",
    "have applied",
    "interviewing",
    "was rejected",
    "skipped",
    "closed",
)
WATCHED = frozenset({"will apply", "have applied", "interviewing"})
DECISIONS_PATH = Path("decisions.csv")
COLUMNS = ("uid", "action", "title", "company", "url", "shown", "ai_label", "ai_reason", "notes")
REQUIRED = ("uid", "action")


class DecisionsError(Exception):
    """Raised when the decisions file can't be read or written."""


@dataclass
class Decisions:
    path: Path
    actions: dict[str, str | None] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    _raw: bytes = b""
    _columns: list[str] = field(default_factory=lambda: list(COLUMNS))
    _rows: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "Decisions":
        decisions = cls(path)
        if not path.is_file():
            return decisions
        decisions._raw = path.read_bytes()
        try:
            text = decisions._raw.decode("utf-8-sig")
            if not text.strip():
                return decisions
            reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
            columns = reader.fieldnames or []
            missing = [c for c in REQUIRED if c not in columns]
            if missing:
                raise DecisionsError(f"{path.name}: missing column {', '.join(missing)}")
            decisions._columns = list(columns)
            first_line: dict[str, int] = {}
            for row in reader:
                decisions._read_row(row, reader.line_num, first_line)
        except (UnicodeDecodeError, csv.Error) as exc:
            raise DecisionsError(f"{path.name}: not a readable CSV file ({exc})") from exc
        return decisions

    def known(self) -> set[str]:
        return set(self.actions)

    def action(self, uid: str) -> str | None:
        return self.actions.get(uid)

    def row(self, uid: str) -> dict[str, str] | None:
        return self._rows.get(uid)

    def watched(self, uid: str) -> bool:
        if uid not in self.actions:
            return False
        action = self.actions[uid]
        return action is None or action in WATCHED

    def append(
        self,
        postings: Iterable[Posting],
        today: str,
        verdicts: Mapping[str, Verdict] | None = None,
    ) -> None:
        verdicts = verdicts or {}
        new = [p for p in postings if p.uid not in self.actions]
        if not new:
            return
        newline = "\r\n" if b"\r\n" in self._raw else "\n"
        out = io.StringIO(newline="")
        writer = csv.DictWriter(
            out, fieldnames=self._columns, extrasaction="ignore", lineterminator=newline
        )
        if not self._raw.strip():
            writer.writeheader()
        written: list[dict[str, str]] = []
        for p in new:
            verdict = verdicts.get(p.uid)
            row = {
                "uid": p.uid,
                "action": "open",
                "title": csv_safe(p.title),
                "company": csv_safe(p.company),
                "url": p.url,
                "shown": today,
                "ai_label": verdict.label if verdict else "",
                "ai_reason": csv_safe(verdict.reason) if verdict else "",
                "notes": "",
            }
            writer.writerow(row)
            written.append(row)
        raw = self._raw if self._raw.strip() else b""
        if raw and not raw.endswith(b"\n"):
            raw += newline.encode("ascii")
        self._write(raw + out.getvalue().encode("utf-8"))
        self.actions.update({p.uid: "open" for p in new})
        self._rows.update({r["uid"]: {c: r.get(c, "") for c in self._columns} for r in written})

    def _read_row(self, row: dict, line: int, first_line: dict[str, int]) -> None:
        uid = (row.get("uid") or "").strip()
        if not uid:
            self.problems.append(f"{self.path.name} line {line}: no uid; row ignored")
            return
        if uid in first_line:
            self.problems.append(
                f"{self.path.name} lines {first_line[uid]} and {line}: {uid} is listed twice"
            )
            return
        first_line[uid] = line
        self._rows[uid] = {k: v or "" for k, v in row.items() if isinstance(k, str)}
        raw_action = row.get("action") or ""
        action = " ".join(raw_action.split()).lower()
        if action in ACTIONS:
            self.actions[uid] = action
        else:
            self.actions[uid] = None
            self.problems.append(
                f"{self.path.name} line {line}: unknown action {raw_action.strip()!r} for {uid}; "
                f"use one of: {', '.join(ACTIONS)}"
            )

    def _write(self, data: bytes) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, self.path)
        except OSError as exc:
            Path(tmp).unlink(missing_ok=True)
            raise DecisionsError(
                f"{self.path.name}: could not save new rows ({exc}); "
                "if it is open in another program, close it and run again"
            ) from exc
        self._raw = data
