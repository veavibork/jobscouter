"""State files in the user's private repo: what was shown, what the user decided."""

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
ATTENTION_FILE = "attention.json"
ISSUES_FILE = "issues.json"
DECISIONS = ("applied", "skipped")
TRACKING_KEYS = ("first_seen", "last_seen")
MAX_PROCESSED_ISSUES = 200


class StateError(Exception):
    """Raised when a state file is unreadable. The run stops rather than reset state."""


@dataclass
class State:
    seen: dict[str, dict[str, Any]] = field(default_factory=dict)
    decisions: dict[str, dict[str, Any]] = field(default_factory=dict)
    attention: list[dict[str, Any]] = field(default_factory=list)
    processed_issues: list[int] = field(default_factory=list)

    @classmethod
    def load(cls, state_dir: Path) -> "State":
        seen = _read(state_dir / SEEN_FILE, {})
        decisions = _read(state_dir / DECISIONS_FILE, {})
        attention = _read(state_dir / ATTENTION_FILE, [])
        issues = _read(state_dir / ISSUES_FILE, {"processed": []})
        _check_mapping(SEEN_FILE, seen, _check_seen_entry)
        _check_mapping(DECISIONS_FILE, decisions, _check_decision_entry)
        if not isinstance(attention, list) or not all(isinstance(a, dict) for a in attention):
            raise StateError(f"{ATTENTION_FILE}: must be a list of objects")
        processed = issues.get("processed") if isinstance(issues, dict) else None
        if not isinstance(processed, list) or not all(
            isinstance(n, int) and not isinstance(n, bool) for n in processed
        ):
            raise StateError(f"{ISSUES_FILE}: processed must be a list of issue numbers")
        return cls(seen, decisions, attention, processed)

    def save(self, state_dir: Path) -> None:
        state_dir.mkdir(parents=True, exist_ok=True)
        _write(state_dir / SEEN_FILE, self.seen)
        _write(state_dir / DECISIONS_FILE, self.decisions)
        _write(state_dir / ATTENTION_FILE, self.attention)
        recent = sorted(set(self.processed_issues))[-MAX_PROCESSED_ISSUES:]
        _write(state_dir / ISSUES_FILE, {"processed": recent})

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

    def record(self, uid: str, ticked: set[str], today: str, issue: int) -> dict[str, Any] | None:
        if not ticked or not ticked <= set(DECISIONS):
            raise ValueError(f"ticked must be a non-empty subset of {DECISIONS}")
        seen = self.seen.get(uid, {})
        details = {k: v for k, v in seen.items() if k not in TRACKING_KEYS}
        title = details.get("title") or self.decisions.get(uid, {}).get("title") or uid
        if len(ticked) > 1:
            return self._flag(
                uid, title, f"both boxes were ticked in issue #{issue}; nothing recorded"
            )
        (decision,) = ticked
        existing = self.decisions.get(uid)
        if existing is None:
            self.decisions[uid] = {
                "decision": decision,
                "decided_on": today,
                "issue": issue,
                **details,
            }
            return None
        if existing["decision"] == decision:
            return None
        return self._flag(
            uid,
            title,
            f"issue #{issue} says {decision!r} but decisions.json says {existing['decision']!r}; "
            f"kept {existing['decision']!r}. Edit state/decisions.json to change it",
        )

    def _flag(self, uid: str, title: str, message: str) -> dict[str, Any]:
        note = {"uid": uid, "title": title, "message": message}
        if note not in self.attention:
            self.attention.append(note)
        return note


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
