"""The local HTML viewer: serves the page and the postings as JSON (ADR 0015)."""

import hmac
import json
import secrets
import threading
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from jobscouter.decisions import ACTIONS, DECISIONS_PATH, Decisions, DecisionsError
from jobscouter.digest import format_pay
from jobscouter.filters import annual_top
from jobscouter.location import classify_us_location
from jobscouter.paytext import with_text_pay
from jobscouter.store import STORE_PATH, PostingStore, StoredPosting, StoreError

HOST = "127.0.0.1"
STATIC = {
    "": ("index.html", "text/html; charset=utf-8"),
    "app.js": ("app.js", "text/javascript; charset=utf-8"),
    "app.css": ("app.css", "text/css; charset=utf-8"),
    "favicon.ico": ("favicon.ico", "image/x-icon"),
}
MAX_BODY = 1_000_000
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
CHANGED_ON_DISK = (
    "decisions.csv changed on disk since this page loaded it. Reload the page to see the latest."
)
_VERDICT = {True: "US", False: "outside US", None: "location unclear"}
_JSON_ESCAPES = str.maketrans({"<": "\\u003c", ">": "\\u003e", "&": "\\u0026"})


class ViewerServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, home: Path, port: int, key: str) -> None:
        super().__init__((HOST, port), _Handler)
        self.home = home
        self.key = key
        self.lock = threading.Lock()

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.server_address[1]}/{self.key}/"


def make_server(home: Path, port: int = 0, key: str | None = None) -> ViewerServer:
    return ViewerServer(home, port, key or secrets.token_urlsafe(32))


def postings_payload(home: Path) -> dict[str, Any]:
    decisions = Decisions.load(home / DECISIONS_PATH)
    problems = list(decisions.problems)
    stored: dict[str, StoredPosting] = {}
    if (home / STORE_PATH).is_file():
        with closing(PostingStore.open(home / STORE_PATH, read_only=True)) as store:
            stored = {r.posting.uid: r for r in store.records()}
            problems += store.problems
    rows = [_row(uid, decisions, stored.get(uid)) for uid in decisions.actions]
    return {
        "postings": rows,
        "problems": problems,
        "version": decisions.version,
        "actions": list(ACTIONS),
    }


def description(home: Path, uid: str) -> str | None:
    if not (home / STORE_PATH).is_file():
        return None
    with closing(PostingStore.open(home / STORE_PATH, read_only=True)) as store:
        posting = store.get(uid)
    return None if posting is None else posting.description


def _row(uid: str, decisions: Decisions, record: StoredPosting | None) -> dict[str, Any]:
    cells = decisions.row(uid) or {}
    base = {
        "uid": uid,
        "action": decisions.action(uid) or "",
        "action_text": cells.get("action", "").strip(),
        "shown": cells.get("shown", ""),
        "ai_label": cells.get("ai_label", ""),
        "ai_reason": cells.get("ai_reason", ""),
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
        }
    p = with_text_pay(record.posting)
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
        "best_annual": max(usd) if usd else None,
        "posted": p.posted,
        "first_seen": record.first_seen,
        "gone_since": record.gone_since,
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
        elif rest == "api/action":
            self._save_action(body)
        else:
            self._send_error(HTTPStatus.METHOD_NOT_ALLOWED)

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

    def _save_action(self, body: bytes) -> None:
        if not self._origin_ok():
            self._send_error(HTTPStatus.FORBIDDEN)
            return
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if content_type != "application/json":
            self._send_error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            return
        request = _action_request(body)
        if request is None:
            self._send_error(HTTPStatus.BAD_REQUEST)
            return
        uids, action, version = request
        with self.server.lock:
            try:
                decisions = Decisions.load(self.server.home / DECISIONS_PATH)
                if version != decisions.version:
                    self._send_json(HTTPStatus.CONFLICT, {"error": CHANGED_ON_DISK})
                    return
                decisions.update({uid: {"action": action} for uid in uids})
            except KeyError:
                self._send_error(HTTPStatus.NOT_FOUND)
                return
            except ValueError:
                self._send_error(HTTPStatus.BAD_REQUEST)
                return
            except DecisionsError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return
        result = {"uids": uids, "action": action, "version": decisions.version}
        self._send_json(HTTPStatus.OK, result)

    def _description(self, query: str) -> None:
        uids = parse_qs(query).get("uid", [])
        if len(uids) != 1 or not uids[0]:
            self._send_error(HTTPStatus.NOT_FOUND)
            return
        self._api(lambda: _found(description(self.server.home, uids[0])))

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


def _action_request(body: bytes) -> tuple[list[str], str, str] | None:
    try:
        data = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    uids, action, version = data.get("uids"), data.get("action"), data.get("version")
    if not isinstance(uids, list) or not uids or not all(isinstance(u, str) for u in uids):
        return None
    if not isinstance(action, str) or not isinstance(version, str):
        return None
    return list(dict.fromkeys(uids)), action, version


def _found(text: str | None) -> dict[str, str] | None:
    return None if text is None else {"description": text}
