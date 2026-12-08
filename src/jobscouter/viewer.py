"""The local HTML viewer: serves the page and the postings as JSON (ADR 0015)."""

import hmac
import json
import secrets
import subprocess
import sys
import threading
import time
import unicodedata
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import IO, Any
from urllib.parse import parse_qs, urlsplit

from jobscouter.config import ConfigError, load_config
from jobscouter.decisions import (
    ACTIONS,
    AI_GAPS,
    DECISIONS_PATH,
    IN_PROGRESS,
    UPDATED,
    Decisions,
    DecisionsError,
    split_gaps,
)
from jobscouter.filters import annual_top
from jobscouter.formatting import format_pay, format_range, plain_line
from jobscouter.location import classify_us_location
from jobscouter.paytext import with_text_pay
from jobscouter.posting import Posting
from jobscouter.store import STORE_PATH, PostingStore, StoredPosting, StoreError
from jobscouter.workplace import STRONG, WEAK, check_workplace

HOST = "127.0.0.1"
STATIC = {
    "": ("index.html", "text/html; charset=utf-8"),
    "app.js": ("app.js", "text/javascript; charset=utf-8"),
    "app.css": ("app.css", "text/css; charset=utf-8"),
    "favicon.ico": ("favicon.ico", "image/x-icon"),
}
MAX_BODY = 1_000_000
MAX_NOTE_LENGTH = 2000
MAX_QUERY_LENGTH = 200
MAX_QUERY_WORDS = 20
SHORT_PAY_LIMIT = 40
SNIPPET_LIMIT = 200
NOTES = "notes"
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}
JOBS = ("run", "review")
JOB_RUNNING = "A job is already running. Wait for it to finish."
SAVE_DURING_JOB = "A job is running and may change decisions.csv. Save again when it finishes."
CHANGED_ON_DISK = (
    "decisions.csv changed on disk since this page loaded it. Reload the page to see the latest."
)
PROGRESS_PREFIX = "progress: "
MAX_PROGRESS_LENGTH = 80
_VERDICT = {True: "US", False: "outside US", None: "location unclear"}
_JSON_ESCAPES = str.maketrans({"<": "\\u003c", ">": "\\u003e", "&": "\\u0026"})


@dataclass
class Job:
    kind: str | None = None
    running: bool = False
    code: int | None = None
    output: str = ""
    progress: str = ""
    started: float = 0.0
    finished: float = 0.0

    def payload(self) -> dict[str, Any]:
        end = time.monotonic() if self.running else self.finished
        return {
            "kind": self.kind,
            "running": self.running,
            "code": self.code,
            "output": self.output,
            "progress": self.progress,
            "seconds": int(end - self.started) if self.kind else 0,
        }


Runner = Callable[[Path, str, Callable[[str], None]], tuple[int, str]]


class ViewerServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, home: Path, port: int, key: str) -> None:
        super().__init__((HOST, port), _Handler)
        self.home = home
        self.key = key
        self.lock = threading.Lock()
        self.job = Job()
        self.runner: Runner = run_job

    def start_job(self, kind: str) -> bool:
        with self.lock:
            if self.job.running:
                return False
            self.job = Job(kind=kind, running=True, started=time.monotonic())
        threading.Thread(target=self._run_job, args=(kind,), daemon=True).start()
        return True

    def _progress(self, text: str) -> None:
        with self.lock:
            self.job.progress = text[:MAX_PROGRESS_LENGTH]

    def _run_job(self, kind: str) -> None:
        try:
            code, output = self.runner(self.home, kind, self._progress)
        except OSError as exc:
            code, output = -1, f"Could not start the job: {exc}"
        with self.lock:
            self.job.running, self.job.code, self.job.output = False, code, output
            self.job.progress, self.job.finished = "", time.monotonic()

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.server_address[1]}/{self.key}/"


def make_server(home: Path, port: int = 0, key: str | None = None) -> ViewerServer:
    return ViewerServer(home, port, key or secrets.token_urlsafe(32))


def job_command(home: Path, kind: str) -> list[str]:
    command = [sys.executable, "-m", "jobscouter", kind, "--home", str(home.resolve())]
    return [*command, "--progress"] if kind == "run" else command


def run_job(home: Path, kind: str, progress: Callable[[str], None]) -> tuple[int, str]:
    return run_command(job_command(home, kind), progress)


def run_command(command: list[str], progress: Callable[[str], None]) -> tuple[int, str]:
    # Passes stderr progress lines to progress; returns the exit code and stdout + other stderr.
    errors: list[str] = []

    def read_errors(stream: IO[bytes]) -> None:
        for raw in stream:
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            if line.startswith(PROGRESS_PREFIX):
                progress(line.removeprefix(PROGRESS_PREFIX))
            else:
                errors.append(line + "\n")

    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:  # noqa: S603
        if proc.stdout is None or proc.stderr is None:
            raise OSError("the job's output pipes did not open")
        reader = threading.Thread(target=read_errors, args=(proc.stderr,), daemon=True)
        reader.start()
        out = proc.stdout.read()
        reader.join()
        code = proc.wait()
    text = out.decode("utf-8", errors="replace").replace("\r\n", "\n")
    return code, text + "".join(errors)


def postings_payload(home: Path) -> dict[str, Any]:
    decisions = Decisions.load(home / DECISIONS_PATH)
    problems = list(decisions.problems)
    stored: dict[str, StoredPosting] = {}
    if (home / STORE_PATH).is_file():
        with closing(PostingStore.open(home / STORE_PATH, read_only=True)) as store:
            stored = {r.posting.uid: r for r in store.records()}
            problems += store.problems
    minimum = minimum_pay(home)
    rows = [_row(uid, decisions, stored.get(uid), minimum) for uid in decisions.actions]
    return {
        "postings": rows,
        "problems": problems,
        "version": decisions.version,
        "actions": list(ACTIONS),
        "in_progress": list(IN_PROGRESS),
    }


def description(home: Path, uid: str) -> str | None:
    if not (home / STORE_PATH).is_file():
        return None
    with closing(PostingStore.open(home / STORE_PATH, read_only=True)) as store:
        posting = store.get(uid)
    return None if posting is None else posting.description


def search(home: Path, query: str) -> list[str]:
    words = query.casefold().split()
    decisions = Decisions.load(home / DECISIONS_PATH)
    stored: dict[str, Posting] = {}
    if words and (home / STORE_PATH).is_file():
        with closing(PostingStore.open(home / STORE_PATH, read_only=True)) as store:
            stored = {uid: p for uid in decisions.actions if (p := store.get(uid))}
    found = []
    for uid in decisions.actions:
        cells = decisions.row(uid) or {}
        p = stored.get(uid)
        fields = [cells.get(name, "") for name in ("ai_reason", AI_GAPS, NOTES)]
        if p is None:
            fields += [cells.get("title", ""), cells.get("company", "")]
        else:
            fields += [p.title, p.company, p.location, p.description]
        haystack = " ".join(fields).casefold()
        if all(word in haystack for word in words):
            found.append(uid)
    return found


def minimum_pay(home: Path) -> int:
    try:
        return load_config(home / "config").filters.salary.min_annual
    except ConfigError:
        return 0


def short_pay(posting: Posting, minimum: int, currency: str = "USD") -> str:
    if not posting.pay:
        return "pay not listed"
    ranges = sorted((p for p in posting.pay if p.currency == currency), key=annual_top)
    if not ranges:
        return f"not listed in {currency}"
    meeting = [p for p in ranges if annual_top(p) >= minimum]
    chosen = meeting[0] if meeting else ranges[-1]
    return plain_line(format_range(chosen, with_label=False), SHORT_PAY_LIMIT)


def arrangement(remote: bool | None, hybrid: str | None) -> str:
    if remote is None:
        return "not stated"
    if remote is False or hybrid == STRONG:
        return "hybrid or office"
    return "possibly hybrid" if hybrid == WEAK else "remote"


def _row(
    uid: str, decisions: Decisions, record: StoredPosting | None, minimum: int = 0
) -> dict[str, Any]:
    cells = decisions.row(uid) or {}
    base = {
        "uid": uid,
        "action": decisions.action(uid) or "",
        "action_text": cells.get("action", "").strip(),
        "shown": cells.get("shown", ""),
        "updated": cells.get(UPDATED, ""),
        "ai_label": cells.get("ai_label", ""),
        "ai_gaps": split_gaps(cells.get(AI_GAPS, "")),
        "ai_reason": cells.get("ai_reason", ""),
        "notes": cells.get(NOTES, ""),
    }
    if record is None:
        url = cells.get("url", "")
        return base | {
            "in_store": False,
            "title": cells.get("title", "") or uid,
            "company": cells.get("company", ""),
            "url": url if url.startswith("https://") else "",
            "company_url": "",
            "location": "",
            "remote": None,
            "verdict": _VERDICT[None],
            "pay": "",
            "best_annual": None,
            "posted": "",
            "first_seen": None,
            "gone_since": None,
            "hybrid": "",
            "hybrid_evidence": "",
            "pay_short": "",
            "arrangement": "",
            "snippet": "",
        }
    p = with_text_pay(record.posting)
    hybrid, evidence = check_workplace(p)
    usd = [annual_top(pay) for pay in p.pay if pay.currency == "USD"]
    return base | {
        "in_store": True,
        "title": p.title,
        "company": p.company,
        "url": p.url,
        "company_url": p.company_url,
        "location": p.location,
        "remote": p.remote,
        "verdict": _VERDICT[classify_us_location(p.location, p.country)],
        "pay": format_pay(p),
        "pay_short": short_pay(p, minimum),
        "arrangement": arrangement(p.remote, hybrid),
        "snippet": plain_line(p.description, SNIPPET_LIMIT),
        "best_annual": max(usd) if usd else None,
        "posted": p.posted,
        "first_seen": record.first_seen,
        "gone_since": record.gone_since,
        "hybrid": hybrid or "",
        "hybrid_evidence": evidence,
    }


class _Handler(BaseHTTPRequestHandler):
    server: ViewerServer
    server_version = "jobscouter"
    sys_version = ""

    def do_GET(self) -> None:
        if not self._host_ok():
            self._send_error(HTTPStatus.FORBIDDEN)
            return
        parts = urlsplit(self.path)
        rest = self._after_key(parts.path)
        if rest is None:
            self._send_error(HTTPStatus.NOT_FOUND)
        elif rest in STATIC:
            name, content_type = STATIC[rest]
            body = resources.files("jobscouter").joinpath("web", name).read_bytes()
            self._send(HTTPStatus.OK, body, content_type)
        elif rest == "api/postings":
            self._api(lambda: postings_payload(self.server.home))
        elif rest == "api/description":
            self._description(parts.query)
        elif rest == "api/search":
            self._search(parts.query)
        elif rest == "api/job":
            with self.server.lock:
                job = self.server.job.payload()
            self._send_json(HTTPStatus.OK, job)
        else:
            self._send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        body = self._read_body()
        if body is None:
            return
        if not self._host_ok():
            self._send_error(HTTPStatus.FORBIDDEN)
            return
        rest = self._after_key(urlsplit(self.path).path)
        if rest is None:
            self._send_error(HTTPStatus.NOT_FOUND)
        elif rest not in ("api/action", "api/notes", "api/job"):
            self._send_error(HTTPStatus.METHOD_NOT_ALLOWED)
        elif not self._origin_ok():
            self._send_error(HTTPStatus.FORBIDDEN)
        elif not self._is_json():
            self._send_error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
        elif rest == "api/action":
            self._save_action(body)
        elif rest == "api/notes":
            self._save_note(body)
        else:
            self._start_job(body)

    def do_PUT(self) -> None:
        self._refuse_change()

    def do_PATCH(self) -> None:
        self._refuse_change()

    def do_DELETE(self) -> None:
        self._refuse_change()

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _refuse_change(self) -> None:
        if self._read_body() is None:
            return
        status = HTTPStatus.METHOD_NOT_ALLOWED if self._host_ok() else HTTPStatus.FORBIDDEN
        self._send_error(status)

    def _host_ok(self) -> bool:
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in (f"{HOST}:{port}", f"localhost:{port}")

    def _after_key(self, path: str) -> str | None:
        parts = path.split("/", 2)
        if len(parts) < 3 or parts[0] != "":
            return None
        if not hmac.compare_digest(parts[1].encode(), self.server.key.encode()):
            return None
        return parts[2]

    def _origin_ok(self) -> bool:
        port = self.server.server_address[1]
        allowed = (f"http://{HOST}:{port}", f"http://localhost:{port}")
        return self.headers.get("Origin", "") in allowed

    def _read_body(self) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.close_connection = True
            self._send_error(HTTPStatus.LENGTH_REQUIRED)
            return None
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True
            self._send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return None
        return self.rfile.read(length)

    def _is_json(self) -> bool:
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        return content_type == "application/json"

    def _start_job(self, body: bytes) -> None:
        kind = _json_object(body).get("kind")
        if kind not in JOBS:
            self._send_error(HTTPStatus.BAD_REQUEST)
        elif self.server.start_job(kind):
            self._send_json(HTTPStatus.ACCEPTED, {"kind": kind, "running": True})
        else:
            self._send_json(HTTPStatus.CONFLICT, {"error": JOB_RUNNING})

    def _save_action(self, body: bytes) -> None:
        request = _action_request(body)
        if request is None:
            self._send_error(HTTPStatus.BAD_REQUEST)
            return
        uids, action, version = request
        today = date.today().isoformat()
        changes = {uid: {"action": action} for uid in uids}
        decisions = self._save(version, changes, UPDATED, today)
        if decisions is not None:
            result = {"uids": uids, "action": action, "version": decisions.version}
            self._send_json(HTTPStatus.OK, result | {"updated": today})

    def _save_note(self, body: bytes) -> None:
        request = _note_request(body)
        if request is None:
            self._send_error(HTTPStatus.BAD_REQUEST)
            return
        uid, notes, version = request
        decisions = self._save(version, {uid: {NOTES: notes}}, NOTES)
        if decisions is not None:
            self._send_json(
                HTTPStatus.OK, {"uid": uid, "notes": notes, "version": decisions.version}
            )

    def _save(
        self,
        version: str,
        changes: dict[str, dict[str, str]],
        column: str,
        today: str | None = None,
    ) -> Decisions | None:
        with self.server.lock:
            if self.server.job.running:
                self._send_json(HTTPStatus.CONFLICT, {"error": SAVE_DURING_JOB})
                return None
            try:
                decisions = Decisions.load(self.server.home / DECISIONS_PATH)
                if version != decisions.version:
                    self._send_json(HTTPStatus.CONFLICT, {"error": CHANGED_ON_DISK})
                    return None
                if not all(uid in decisions.actions for uid in changes):
                    self._send_error(HTTPStatus.NOT_FOUND)
                    return None
                decisions.add_column(column)
                decisions.update(changes, today=today)
            except DecisionsError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return None
        return decisions

    def _description(self, query: str) -> None:
        uids = parse_qs(query).get("uid", [])
        if len(uids) != 1 or not uids[0]:
            self._send_error(HTTPStatus.NOT_FOUND)
            return
        self._api(lambda: _found(description(self.server.home, uids[0])))

    def _search(self, query: str) -> None:
        values = parse_qs(query, keep_blank_values=True).get("q", [])
        too_big = values and (
            len(values[0]) > MAX_QUERY_LENGTH or len(values[0].split()) > MAX_QUERY_WORDS
        )
        if len(values) != 1 or too_big:
            self._send_error(HTTPStatus.BAD_REQUEST)
            return
        self._api(lambda: {"uids": search(self.server.home, values[0])})

    def _api(self, build) -> None:
        try:
            data = build()
        except (DecisionsError, StoreError) as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return
        if data is None:
            self._send_error(HTTPStatus.NOT_FOUND)
            return
        self._send_json(HTTPStatus.OK, data)

    def _send_json(self, status: HTTPStatus, data: Any) -> None:
        text = json.dumps(data, ensure_ascii=False).translate(_JSON_ESCAPES)
        self._send(status, text.encode("utf-8"), "application/json; charset=utf-8")

    def _send_error(self, status: HTTPStatus) -> None:
        self._send(status, status.phrase.encode("ascii"), "text/plain; charset=utf-8")

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


def _json_object(body: bytes) -> dict[str, Any]:
    try:
        data = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _action_request(body: bytes) -> tuple[list[str], str, str] | None:
    data = _json_object(body)
    uids, action, version = data.get("uids"), data.get("action"), data.get("version")
    if not isinstance(uids, list) or not uids or not all(isinstance(u, str) for u in uids):
        return None
    if action not in ACTIONS or not isinstance(version, str):
        return None
    return list(dict.fromkeys(uids)), action, version


def _note_request(body: bytes) -> tuple[str, str, str] | None:
    data = _json_object(body)
    uid, notes, version = data.get("uid"), data.get("notes"), data.get("version")
    if not all(isinstance(v, str) for v in (uid, notes, version)) or not uid:
        return None
    notes = notes.replace("\r\n", "\n").replace("\r", "\n")
    if len(notes) > MAX_NOTE_LENGTH:
        return None
    if any(unicodedata.category(c).startswith("C") and c not in "\n\t" for c in notes):
        return None
    return uid, notes, version


def _found(text: str | None) -> dict[str, str] | None:
    return None if text is None else {"description": text}
