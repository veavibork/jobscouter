"""State files in the personal folder: what was shown, what the user decided."""

import json
import os
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jobscouter.posting import Posting

SEEN_FILE = "seen.json"
DECISIONS_FILE = "decisions.json"
DECISIONS = ("applied", "skipped")


class StateError(Exception):
    """Raised when a state file is unreadable. The run stops rather than reset state."""


@dataclass
class State:
    seen: dict[str, dict[str, Any]] = field(default_factory=dict)
    decisions: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, state_dir: Path) -> "State":
        seen = _read(state_dir / SEEN_FILE, {})
        decisions = _read(state_dir / DECISIONS_FILE, {})
        _check_mapping(SEEN_FILE, seen, _check_seen_entry)
        _check_mapping(DECISIONS_FILE, decisions, _check_decision_entry)
        return cls(seen, decisions)

    def save(self, state_dir: Path) -> None:
        state_dir.mkdir(parents=True, exist_ok=True)
        _write(state_dir / SEEN_FILE, self.seen)
        _write(state_dir / DECISIONS_FILE, self.decisions)

    def known_uids(self) -> set[str]:
        return set(self.seen) | set(self.decisions)

    def mark_seen(self, postings: Iterable[Posting], today: str) -> None:
        for p in postings:
            self.seen.setdefault(
                p.uid,
                {
                    "first_seen": today,
                    "last_seen": today,
                    "posted": p.posted,
                    "title": p.title,
                    "company": p.company,
                    "url": p.url,
                },
            )

    def touch(self, postings: Iterable[Posting], today: str) -> None:
        for p in postings:
            if p.uid in self.seen:
                self.seen[p.uid]["last_seen"] = today


def _read(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise StateError(f"{path.name}: not valid JSON ({exc})") from exc


def _write(path: Path, data: Any) -> None:
    text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _check_mapping(name: str, data: Any, check_entry) -> None:
    if not isinstance(data, dict):
        raise StateError(f"{name}: must be an object")
    for uid, entry in data.items():
        problem = check_entry(entry)
        if problem:
            raise StateError(f"{name}: {uid}: {problem}")


def _check_seen_entry(entry: Any) -> str | None:
    if not isinstance(entry, dict) or not isinstance(entry.get("first_seen"), str):
        return "must be an object with a first_seen date"
    return None


def _check_decision_entry(entry: Any) -> str | None:
    if not isinstance(entry, dict) or entry.get("decision") not in DECISIONS:
        return f"must be an object with decision {' or '.join(DECISIONS)}"
    return None
