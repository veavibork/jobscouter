"""The postings store: every fetched posting, written only by the fetch step (ADR 0013)."""

import dataclasses
import json
import os
import sqlite3
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path

from jobscouter.posting import Pay, PayInterval, Posting

STORE_PATH = Path("state") / "postings.db"
SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE postings (
    uid TEXT PRIMARY KEY,
    board TEXT NOT NULL,
    data TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    changed TEXT NOT NULL,
    gone_since TEXT
);
CREATE INDEX postings_board ON postings (board, gone_since);
"""
_UPSERT = """
INSERT INTO postings (uid, board, data, first_seen, last_seen, changed, gone_since)
VALUES (:uid, :board, :data, :today, :today, :today, NULL)
ON CONFLICT (uid) DO UPDATE SET
    board = excluded.board,
    last_seen = excluded.last_seen,
    gone_since = NULL,
    changed = CASE WHEN postings.data = excluded.data
        THEN postings.changed ELSE excluded.changed END,
    data = excluded.data
"""


@dataclasses.dataclass(frozen=True, slots=True)
class StoredPosting:
    posting: Posting
    first_seen: str
    last_seen: str
    gone_since: str | None


class StoreError(Exception):
    """Raised when the postings store can't be read. The run stops."""


class PostingStore:
    def __init__(self, conn: sqlite3.Connection, path: Path, write_on_save: bool) -> None:
        self._conn = conn
        self._path = path
        self._write_on_save = write_on_save
        self.problems: list[str] = []

    @classmethod
    def open(cls, path: Path, read_only: bool = False) -> "PostingStore":
        exists = path.is_file()
        conn = sqlite3.connect(":memory:" if read_only or not exists else path)
        try:
            if read_only and exists:
                source = f"{path.resolve().as_uri()}?mode=ro"
                with closing(sqlite3.connect(source, uri=True)) as src:
                    src.backup(conn)
            _check_schema(conn)
        except sqlite3.DatabaseError as exc:
            conn.close()
            raise StoreError(f"{path.name}: not a readable postings store ({exc})") from exc
        except StoreError:
            conn.close()
            raise
        return cls(conn, path, write_on_save=not read_only and not exists)

    def close(self) -> None:
        self._conn.close()

    def save_fetch(self, fetched: Mapping[str, Sequence[Posting]], today: str) -> list[Posting]:
        gone: list[Posting] = []
        with self._conn:
            for board, postings in fetched.items():
                for p in postings:
                    row = {"uid": p.uid, "board": board, "data": _dump(p), "today": today}
                    self._conn.execute(_UPSERT, row)
                fetched_uids = {p.uid for p in postings}
                query = "SELECT uid, data FROM postings WHERE board = ? AND gone_since IS NULL"
                for uid, data in self._conn.execute(query, (board,)).fetchall():
                    if uid in fetched_uids:
                        continue
                    self._conn.execute(
                        "UPDATE postings SET gone_since = ? WHERE uid = ?", (today, uid)
                    )
                    if (posting := self._load(uid, data)) is not None:
                        gone.append(posting)
        if self._write_on_save:
            self._write_new_file()
        return gone

    def active(self) -> list[Posting]:
        query = "SELECT uid, data FROM postings WHERE gone_since IS NULL ORDER BY rowid"
        rows = self._conn.execute(query).fetchall()
        return [p for uid, data in rows if (p := self._load(uid, data)) is not None]

    def records(self) -> list["StoredPosting"]:
        query = "SELECT uid, data, first_seen, last_seen, gone_since FROM postings ORDER BY rowid"
        found = []
        for uid, data, first_seen, last_seen, gone_since in self._conn.execute(query):
            if (posting := self._load(uid, data)) is not None:
                found.append(StoredPosting(posting, first_seen, last_seen, gone_since))
        return found

    def get(self, uid: str) -> Posting | None:
        row = self._conn.execute("SELECT data FROM postings WHERE uid = ?", (uid,)).fetchone()
        return None if row is None else self._load(uid, row[0])

    def _load(self, uid: str, data: str) -> Posting | None:
        try:
            return _undump(data)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            self.problems.append(f"{self._path.name}: skipped unreadable posting {uid} ({exc})")
            return None

    def _write_new_file(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=self._path.name, suffix=".tmp")
        os.close(fd)
        try:
            with closing(sqlite3.connect(tmp)) as disk:
                self._conn.backup(disk)
            os.replace(tmp, self._path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        self._conn.close()
        self._conn = sqlite3.connect(self._path)
        self._write_on_save = False


def _check_schema(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    tables = conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
    if version == 0 and tables == 0:
        with conn:
            conn.executescript(_SCHEMA)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif version != SCHEMA_VERSION:
        raise StoreError(
            f"postings.db: schema version {version}, expected {SCHEMA_VERSION}; "
            "it was made by a different version of jobscouter"
        )


def _dump(posting: Posting) -> str:
    return json.dumps(dataclasses.asdict(posting), sort_keys=True, ensure_ascii=False)


def _undump(data: str) -> Posting:
    fields = json.loads(data)
    fields["pay"] = tuple(
        Pay(**{**pay, "interval": PayInterval(pay["interval"])}) for pay in fields["pay"]
    )
    return Posting(**fields)
