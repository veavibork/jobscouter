"""Command line entry point: `python -m jobscouter init` and `python -m jobscouter run`."""

import argparse
import io
import logging
import shutil
import sys
import webbrowser
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import requests

from jobscouter import aipass, viewer
from jobscouter.config import FILTERS_FILE, WATCHLIST_FILE, ConfigError, Watchlist, load_config
from jobscouter.decisions import DECISIONS_PATH, Decisions, DecisionsError
from jobscouter.digest import render, write_csv
from jobscouter.filters import FilterResult, apply_filters
from jobscouter.paytext import with_text_pay
from jobscouter.posting import Posting
from jobscouter.sources import SourceError, ashby, greenhouse, lever
from jobscouter.store import STORE_PATH, PostingStore, StoreError

OK, RUN_FAILED, SETUP_ERROR = 0, 1, 2
HOME = Path("local")
EXAMPLES = Path("config")
SOURCES: dict[str, Callable[..., list[Posting]]] = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
}
NOT_YET = {"cargo": "step 8", "workday": "step 9"}

log = logging.getLogger("jobscouter")


@dataclass
class Report:
    today: str
    boards_ok: list[str] = field(default_factory=list)
    boards_failed: list[tuple[str, str]] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    fetched: int = 0
    active: int = 0
    pay_from_text: int = 0
    result: FilterResult | None = None
    gone: int = 0
    ai_labels: Counter[str] | None = None
    digest: Path | None = None
    problems: list[str] = field(default_factory=list)

    def markdown(self) -> str:
        lines = [f"## jobscouter run {self.today}", ""]
        lines.append(
            f"- Boards fetched: {len(self.boards_ok)} ok, {len(self.boards_failed)} failed"
        )
        lines.append(f"- Postings fetched: {self.fetched}")
        lines.append(f"- Postings on boards in your store: {self.active}")
        lines.append(f"- Pay read from description: {self.pay_from_text}")
        if self.result is not None:
            drops = Counter(d.rule for d in self.result.dropped)
            lines.append(f"- New matches: {len(self.result.kept)}")
            if drops:
                lines.append("- Dropped: " + ", ".join(f"{r} {n}" for r, n in drops.most_common()))
        if self.ai_labels is not None:
            counts = ", ".join(f"{label} {n}" for label, n in self.ai_labels.most_common())
            total = self.ai_labels.total()
            lines.append(f"- AI pass: {total} labeled" + (f" ({counts})" if counts else ""))
        if self.gone:
            lines.append(f"- Gone from boards (yours to check): {self.gone}")
        if self.digest:
            lines.append(f"- Digest: {self.digest}")
        if self.problems:
            lines += ["", "### Problems", ""]
            lines += [f"- {problem}" for problem in self.problems]
        if self.unsupported:
            lines += ["", "### Not supported yet (skipped)", ""]
            lines += [f"- {u}" for u in self.unsupported]
        if self.boards_failed:
            lines += ["", "### Failed boards", ""]
            lines += [f"- `{board}`: {reason}" for board, reason in self.boards_failed]
        return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    _use_utf8_output()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    args = _parse(argv)
    if args.command == "init":
        return _init(args.home)
    if args.command == "view":
        return _view(args)
    report = Report(today=args.today)
    try:
        code = _run(args, report)
    except (ConfigError, StoreError, DecisionsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        code = SETUP_ERROR
    print(report.markdown())
    return code


def _use_utf8_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="jobscouter")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="copy the example config into your personal folder")
    run = sub.add_parser("run", help="fetch, filter, and write a digest of new postings")
    view = sub.add_parser("view", help="open the postings viewer in your browser")
    for command in (init, run, view):
        command.add_argument("--home", type=Path, default=HOME, help="your personal folder")
    view.add_argument("--port", type=int, default=0, help="port on 127.0.0.1; 0 picks a free one")
    view.add_argument("--no-browser", action="store_true", help="print the address instead")
    run.add_argument("--today", default=date.today().isoformat())
    run.add_argument("--dry-run", action="store_true", help="print the digest; change nothing")
    args = parser.parse_args(argv)
    if args.command == "run":
        date.fromisoformat(args.today)
    return args


def _view(args: argparse.Namespace) -> int:
    if not (args.home / "config").is_dir():
        print(
            f"error: no personal folder at {args.home}; run `python -m jobscouter init` first",
            file=sys.stderr,
        )
        return SETUP_ERROR
    server = viewer.make_server(args.home, port=args.port)
    if args.no_browser:
        print(f"Open this address in your browser: {server.url}")
    else:
        webbrowser.open(server.url)
        print("The viewer is open in your browser.")
    print("Press Ctrl+C to stop it.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return OK


def _init(home: Path) -> int:
    target = home / "config"
    sources = [EXAMPLES / FILTERS_FILE, EXAMPLES / WATCHLIST_FILE]
    if not all(s.is_file() for s in sources):
        print(f"error: no example config in {EXAMPLES}/; run from the repo folder", file=sys.stderr)
        return SETUP_ERROR
    target.mkdir(parents=True, exist_ok=True)
    for source in sources:
        dest = target / source.name
        if dest.exists():
            print(f"kept your existing {dest}")
        else:
            shutil.copyfile(source, dest)
            print(f"created {dest}")
    print(f"Edit the files in {target}, then run: python -m jobscouter run")
    return OK


def _run(args: argparse.Namespace, report: Report) -> int:
    config_dir = args.home / "config"
    if not config_dir.is_dir():
        print(
            f"error: no personal config in {config_dir}; run `python -m jobscouter init` first",
            file=sys.stderr,
        )
        return SETUP_ERROR
    config = load_config(config_dir)
    boards = _boards(config.watchlist, report)
    if not boards:
        supported = ", ".join(SOURCES)
        print(
            f"error: watchlist has no boards for a supported source ({supported})", file=sys.stderr
        )
        return SETUP_ERROR

    decisions = Decisions.load(args.home / DECISIONS_PATH)
    report.problems += decisions.problems
    store_path = args.home / STORE_PATH
    if store_path.exists():
        PostingStore.open(store_path, read_only=True).close()
    fetched = _fetch_all(boards, report)
    if not report.boards_ok:
        print("error: every board failed; nothing changed", file=sys.stderr)
        return RUN_FAILED

    with closing(PostingStore.open(store_path, read_only=args.dry_run)) as store:
        gone = store.save_fetch(fetched, args.today)
        active = [_with_text_pay(p, report) for p in store.active()]
        report.problems += store.problems
    report.active = len(active)
    watched = [(p, decisions.action(p.uid)) for p in gone if decisions.watched(p.uid)]
    report.gone = len(watched)

    filters = config.filters
    report.result = apply_filters(active, filters, decisions.known())
    kept = report.result.kept
    if args.dry_run:
        print(render(kept, args.today, filters.digest.max_items, watched))
        return OK

    verdicts = {}
    if filters.ai_pass.enabled and kept:
        ai = aipass.label_postings(
            [m.posting for m in kept], filters.ai_pass.question, filters.ai_pass.model
        )
        verdicts = ai.verdicts
        report.ai_labels = Counter(v.label for v in verdicts.values())
        report.problems += ai.problems
    digest = render(kept, args.today, filters.digest.max_items, watched, verdicts)
    try:
        decisions.append((m.posting for m in kept), args.today, verdicts)
    except DecisionsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return RUN_FAILED
    write_csv(kept, args.home / "results" / "latest.csv", verdicts)
    if kept or watched:
        report.digest = _new_digest_path(args.home / "digests", args.today)
        report.digest.write_text(digest, encoding="utf-8", newline="\n")
    return OK


def _new_digest_path(folder: Path, today: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{today}.md"
    n = 2
    while path.exists():
        path = folder / f"{today}-{n}.md"
        n += 1
    return path


def _boards(watchlist: Watchlist, report: Report) -> list[tuple[str, str]]:
    boards = [(src, slug) for src in SOURCES for slug in getattr(watchlist, src)]
    for name, step in NOT_YET.items():
        value = getattr(watchlist, name)
        if value:
            report.unsupported.append(f"{name}: arrives in KICKOFF {step}")
    return boards


def _fetch_all(boards: list[tuple[str, str]], report: Report) -> dict[str, list[Posting]]:
    session = requests.Session()
    fetched: dict[str, list[Posting]] = {}
    for source, slug in boards:
        board = f"{source}:{slug}"
        try:
            fetched[board] = SOURCES[source](slug, session=session)
        except SourceError as exc:
            log.warning("%s", exc)
            report.boards_failed.append((board, str(exc)))
            continue
        report.boards_ok.append(board)
    report.fetched = sum(len(found) for found in fetched.values())
    return fetched


def _with_text_pay(posting: Posting, report: Report) -> Posting:
    enriched = with_text_pay(posting)
    report.pay_from_text += enriched is not posting
    return enriched
