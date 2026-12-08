"""The user's decisions file: one row per posting shown, with their action (ADR 0013)."""

import codecs
import csv
import hashlib
import io
import os
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from jobscouter.aipass import Verdict
from jobscouter.formatting import csv_safe
from jobscouter.posting import Posting

ACTIONS = (
    "open",
    "review me",
    "reviewed",
    "will apply",
    "have applied",
    "interviewing",
    "was rejected",
    "skipped",
    "closed",
)
REVIEW_ME, REVIEWED = "review me", "reviewed"
WATCHED = frozenset({"will apply", "have applied", "interviewing"})
SETTLED = frozenset({"open", "skipped", "closed", "was rejected"})
IN_PROGRESS = tuple(a for a in ACTIONS if a not in SETTLED)
DECISIONS_PATH = Path("decisions.csv")
UPDATED = "updated"
AI_GAPS = "ai_gaps"
COLUMNS = (
    "uid",
    "action",
    "title",
    "company",
    "url",
    "shown",
    UPDATED,
    "ai_label",
    AI_GAPS,
    "ai_reason",
    "notes",
)
REQUIRED = ("uid", "action")
GAP_SEPARATOR = "; "


def gaps_cell(gaps: Iterable[str]) -> str:
    return csv_safe(GAP_SEPARATOR.join(gaps))


def split_gaps(cell: str) -> list[str]:
    return [g.strip() for g in cell.split(";") if g.strip()]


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
    _spans: dict[str, tuple[int, int]] = field(default_factory=dict)
    _exists: bool = False

    @classmethod
    def load(cls, path: Path) -> "Decisions":
        decisions = cls(path)
        if not path.is_file():
            return decisions
        decisions._raw = path.read_bytes()
        decisions._exists = True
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
            start = reader.line_num
            for row in reader:
                decisions._read_row(row, (start, reader.line_num), first_line)
                start = reader.line_num
        except (UnicodeDecodeError, csv.Error) as exc:
            raise DecisionsError(f"{path.name}: not a readable CSV file ({exc})") from exc
        return decisions

    def known(self) -> set[str]:
        return set(self.actions)

    def action(self, uid: str) -> str | None:
        return self.actions.get(uid)

    def row(self, uid: str) -> dict[str, str] | None:
        return self._rows.get(uid)

    @property
    def version(self) -> str:
        return hashlib.sha256(self._raw).hexdigest() if self._exists else ""

    def marked_for_review(self) -> list[str]:
        return [uid for uid, action in self.actions.items() if action == REVIEW_ME]

    def has_columns(self, *names: str) -> bool:
        return all(name in self._columns for name in names)

    def set_action(self, uid: str, action: str, today: str | None = None) -> None:
        self.update({uid: {"action": action}}, today)

    def add_column(self, name: str) -> bool:
        if name in self._columns or not self._raw.strip():
            return False
        bom = codecs.BOM_UTF8 if self._raw.startswith(codecs.BOM_UTF8) else b""
        text = self._raw.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        header = next(reader)
        lines = list(io.StringIO(text, newline=""))
        old = "".join(lines[: reader.line_num])
        ending = old[len(old.rstrip("\r\n")) :] or ("\r\n" if "\r\n" in text else "\n")
        out = io.StringIO(newline="")
        csv.writer(out, lineterminator=ending).writerow([*header, name])
        self._write(bom + (out.getvalue() + "".join(lines[reader.line_num :])).encode("utf-8"))
        self._reload()
        return True

    def update(self, changes: Mapping[str, Mapping[str, str]], today: str | None = None) -> None:
        if not changes:
            return
        if today and UPDATED in self._columns:
            changes = {
                uid: {**values, UPDATED: today}
                if "action" in values and values["action"] != self.actions.get(uid)
                else values
                for uid, values in changes.items()
            }
        for uid, values in changes.items():
            if uid not in self._spans:
                raise KeyError(uid)
            if "action" in values and values["action"] not in ACTIONS:
                raise ValueError(f"unknown action {values['action']!r}")
            missing = [c for c in values if c not in self._columns]
            if missing:
                raise ValueError(f"{self.path.name} has no column {', '.join(missing)}")
        bom = codecs.BOM_UTF8 if self._raw.startswith(codecs.BOM_UTF8) else b""
        lines = list(io.StringIO(self._raw.decode("utf-8-sig"), newline=""))
        for uid in sorted(changes, key=lambda u: self._spans[u][0], reverse=True):
            lines = self._rewrite_row(lines, uid, changes[uid])
        self._write(bom + "".join(lines).encode("utf-8"))
        for uid, values in changes.items():
            self._rows[uid].update(values)
            if "action" in values:
                self.actions[uid] = values["action"]
                self.problems = [p for p in self.problems if f" for {uid};" not in p]

    def _rewrite_row(self, lines: list[str], uid: str, values: Mapping[str, str]) -> list[str]:
        start, end = self._spans[uid]
        while start < end - 1 and not lines[start].strip():
            start += 1
        original = "".join(lines[start:end])
        fields = next(csv.reader(io.StringIO(original, newline=""), strict=True))
        for column, value in values.items():
            index = self._columns.index(column)
            fields += [""] * (index + 1 - len(fields))
            fields[index] = value
        ending = original[len(original.rstrip("\r\n")) :]
        out = io.StringIO(newline="")
        csv.writer(out, lineterminator=ending).writerow(fields)
        return lines[:start] + [out.getvalue()] + lines[end:]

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
        self.refresh()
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
                UPDATED: "",
                "ai_label": verdict.label if verdict else "",
                AI_GAPS: gaps_cell(verdict.gaps) if verdict else "",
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

    def refresh(self) -> None:
        current = self.path.read_bytes() if self.path.is_file() else b""
        if current != self._raw or self.path.is_file() != self._exists:
            self._reload()

    def _reload(self) -> None:
        fresh = Decisions.load(self.path)
        for name in ("actions", "problems", "_raw", "_columns", "_rows", "_spans", "_exists"):
            setattr(self, name, getattr(fresh, name))

    def _read_row(self, row: dict, span: tuple[int, int], first_line: dict[str, int]) -> None:
        line = span[1]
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
        self._spans[uid] = span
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
        self._exists = True
