"""Command line entry point: `python -m jobscouter init|run|review|view`."""

import argparse
import io
import logging
import shutil
import sys
import webbrowser
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import requests

from jobscouter import aipass, cargo, find, kaggle, links, scout, viewer
from jobscouter.boards import BOARDS_PATH, BoardList, BoardsError
from jobscouter.cargo import CargoError
from jobscouter.config import (
    FILTERS_FILE,
    WATCHLIST_FILE,
    Config,
    ConfigError,
    Watchlist,
    load_config,
    load_watchlist,
)
from jobscouter.decisions import (
    AI_GAPS,
    DECISIONS_PATH,
    REVIEW_ME,
    REVIEWED,
    UPDATED,
    Decisions,
    DecisionsError,
    gaps_cell,
)
from jobscouter.filters import FilterResult, apply_filters, wanted_check
from jobscouter.formatting import csv_safe, format_pay, plain_line
from jobscouter.kaggle import KaggleError
from jobscouter.paytext import with_text_pay
from jobscouter.posting import Posting
from jobscouter.sources import (
    SourceError,
    ashby,
    greenhouse,
    lever,
    rippling,
    smartrecruiters,
    workday,
)
from jobscouter.sources._fetch import Challenged, RateLimited
from jobscouter.store import STORE_PATH, PostingStore, StoreError
from jobscouter.watchlist_edit import WatchlistEditError, add_boards

OK, RUN_FAILED, SETUP_ERROR = 0, 1, 2
HOME = Path("local")
EXAMPLES = Path("config")
SOURCES: dict[str, Callable[..., list[Posting]]] = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
    "workday": workday.fetch,
    "smartrecruiters": smartrecruiters.fetch,
    "rippling": rippling.fetch,
}

log = logging.getLogger("jobscouter")


@dataclass
class Report:
    today: str
    boards_ok: list[str] = field(default_factory=list)
    boards_failed: list[tuple[str, str]] = field(default_factory=list)
    fetched: int = 0
    active: int = 0
    pay_from_text: int = 0
    result: FilterResult | None = None
    gone: list[str] = field(default_factory=list)
    ai_labels: Counter[str] | None = None
    profile: str = ""
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    kaggle: str = ""
    kaggle_added: list[str] = field(default_factory=list)
    cargo: str = ""
    cargo_added: list[str] = field(default_factory=list)
    rate_limited: Counter[str] = field(default_factory=Counter)
    challenged: set[str] = field(default_factory=set)

    def markdown(self) -> str:
        lines = [f"## jobscouter run {self.today}", ""]
        if self.kaggle:
            lines.append(f"- Kaggle: {self.kaggle}")
        if self.cargo:
            lines.append(f"- Cargo: {self.cargo}")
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
        if self.profile:
            lines.append(f"- Profile: {self.profile}")
        if self.gone:
            lines.append(f"- Gone from boards (yours to check): {len(self.gone)}")
            lines += ["", "### Gone from boards (yours to check)", ""]
            lines += [f"- {line}" for line in self.gone]
        if self.kaggle_added:
            lines += ["", "### New boards from Kaggle", ""]
            lines += [f"- {line}" for line in self.kaggle_added]
        if self.cargo_added:
            lines += ["", "### New boards from Cargo", ""]
            lines += [f"- {line}" for line in self.cargo_added]
        if self.notes:
            lines += ["", "### Notes", ""]
            lines += [f"- {note}" for note in self.notes]
        if self.problems:
            lines += ["", "### Problems", ""]
            lines += [f"- {problem}" for problem in self.problems]
        if skipped := {s: n for s, n in self.rate_limited.items() if n}:
            lines += ["", "### Skipped after a rate limit or bot check", ""]
            lines += [
                f"- {source}: {n} boards skipped after a bot check (ADR 0021)"
                if source in self.challenged
                else f"- {source}: {n} boards skipped after a rate limit; try again later"
                for source, n in skipped.items()
            ]
        if self.boards_failed:
            lines += ["", "### Failed boards", ""]
            lines += [f"- `{board}`: {reason}" for board, reason in self.boards_failed]
        return "\n".join(lines) + "\n"


@dataclass
class ReviewReport:
    marked: int = 0
    labels: Counter[str] = field(default_factory=Counter)
    profile: str = ""
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def markdown(self) -> str:
        lines = ["## jobscouter review", "", f"- Marked '{REVIEW_ME}': {self.marked}"]
        if self.marked:
            counts = ", ".join(f"{label} {n}" for label, n in self.labels.most_common())
            lines.append(f"- Reviewed: {self.labels.total()}" + (f" ({counts})" if counts else ""))
        if self.profile:
            lines.append(f"- Profile: {self.profile}")
        if self.notes:
            lines += ["", "### Notes", ""]
            lines += [f"- {note}" for note in self.notes]
        if self.problems:
            lines += ["", "### Problems", ""]
            lines += [f"- {problem}" for problem in self.problems]
        return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    _use_utf8_output()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    args = _parse(argv)
    if args.command == "init":
        return _init(args.home)
    if args.command == "view":
        return _view(args)
    if args.command == "find":
        print(find.render(find.find_boards(args.names)))
        return OK
    if args.command == "add-link":
        return _add_links(args)
    if args.command == "scout":
        return _scout(args)
    report: Report | ReviewReport
    try:
        if args.command == "review":
            report = ReviewReport()
            code = _review(args.home, report)
        else:
            report = Report(today=args.today)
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
    run = sub.add_parser("run", help="fetch, filter, and add new matches to decisions.csv")
    review = sub.add_parser("review", help=f"ask Claude about the rows marked '{REVIEW_ME}'")
    view = sub.add_parser("view", help="open the postings viewer in your browser")
    adder = sub.add_parser("add-link", help="watch the job boards behind job links")
    scouter = sub.add_parser(
        "scout", help="show what each watched board would give; changes nothing"
    )
    for command in (init, run, review, view, adder, scouter):
        command.add_argument("--home", type=Path, default=HOME, help="your personal folder")
    finder = sub.add_parser("find", help="look up companies' job boards; changes nothing")
    finder.add_argument("names", nargs="+", help='company names, for example "Sprout Social"')
    adder.add_argument("links", nargs="*", help="job links")
    adder.add_argument("--file", type=Path, help="a text file with one link per line")
    view.add_argument("--port", type=int, default=0, help="port on 127.0.0.1; 0 picks a free one")
    view.add_argument("--no-browser", action="store_true", help="print the address instead")
    run.add_argument("--today", default=date.today().isoformat())
    run.add_argument("--dry-run", action="store_true", help="list new matches; change nothing")
    run.add_argument("--progress", action="store_true", help="print a line per board to stderr")
    args = parser.parse_args(argv)
    if args.command == "run":
        date.fromisoformat(args.today)
    return args


def _add_links(args: argparse.Namespace) -> int:
    try:
        urls = list(args.links) + (_read_links(args.file) if args.file else [])
        watchlist = load_watchlist(args.home / "config")
        workday.USER_AGENT = watchlist.workday_user_agent
        boards = BoardList.load(args.home / BOARDS_PATH)
    except (OSError, ConfigError, BoardsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return SETUP_ERROR
    if not urls:
        print("error: no links given; pass links or --file", file=sys.stderr)
        return SETUP_ERROR
    watched = {(s, slug.lower()) for s in SOURCES for slug in getattr(watchlist, s)}
    ruled_out = boards.ruled_out()
    seen: set[tuple[str, str]] = set()
    additions: dict[str, list[str]] = {}
    added, skipped = [], []
    http = requests.Session()
    for url in urls:
        link = links.classify(url)
        if links.key_of(link) in seen:
            checked = links.Checked("same board as an earlier link")
        else:
            checked = links.check(link, watched, ruled_out, http, _off(watchlist))
        if checked.key in seen and checked.add is not None:
            checked = links.Checked("same board as an earlier link")
        if checked.key:
            seen.add(checked.key)
        line = f"{links.shown(url)}: {checked.text}"
        if checked.add is not None:
            source, slug = checked.add
            additions.setdefault(source, []).append(slug)
            added.append(line)
        else:
            skipped.append(line)
    try:
        add_boards(args.home / "config" / WATCHLIST_FILE, additions)
    except (OSError, WatchlistEditError) as exc:
        print(_links_report(len(urls), [], added + skipped, boards.problems))
        print(f"error: {exc}", file=sys.stderr)
        return RUN_FAILED
    print(_links_report(len(urls), added, skipped, boards.problems))
    return OK


def _scout(args: argparse.Namespace) -> int:
    try:
        config = load_config(args.home / "config")
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return SETUP_ERROR
    workday.USER_AGENT = config.watchlist.workday_user_agent
    for note in _off_notes(config.watchlist):
        print(f"note: {note}")
    boards = _boards(config.watchlist)
    print(scout.render(scout.scout(boards, config.filters, requests.Session())))
    return OK


def _read_links(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def _links_report(count: int, added: list[str], skipped: list[str], problems: list[str]) -> str:
    lines = [
        "## jobscouter add-link",
        "",
        f"- Links: {count}",
        f"- Added to watchlist.yml: {len(added)}",
    ]
    for title, items in (("Added", added), ("Not added", skipped), ("Problems", problems)):
        if items:
            lines += ["", f"### {title}", ""] + [f"- {item}" for item in items]
    return "\n".join(lines) + "\n"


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
    workday.USER_AGENT = config.watchlist.workday_user_agent
    report.problems += config.notes
    say = _progress_printer(args.progress)
    watchlist = config.watchlist
    if watchlist.kaggle and not args.dry_run:
        watchlist = _discover(args.home, config, report, say)
    if watchlist.cargo and not args.dry_run:
        config = config.model_copy(update={"watchlist": watchlist})
        watchlist = _discover_cargo(args.home, config, report, say, args.today)
    report.notes += _off_notes(watchlist)
    boards = _boards(watchlist)
    if not boards:
        supported = ", ".join(SOURCES)
        print(
            f"error: watchlist has no boards for a supported source ({supported})", file=sys.stderr
        )
        for note in report.notes:
            print(f"note: {note}", file=sys.stderr)
        return SETUP_ERROR

    decisions = Decisions.load(args.home / DECISIONS_PATH)
    report.problems += decisions.problems
    store_path = args.home / STORE_PATH
    stored = PostingStore.open(store_path, read_only=True) if store_path.exists() else None
    try:
        lean = {
            "wanted": wanted_check(config.filters),
            "known": stored.get if stored is not None else None,
        }
        options = {
            "workday": {**lean, "today": date.fromisoformat(args.today)},
            "smartrecruiters": lean,
            "rippling": lean,
        }
        fetched = _fetch_all(boards, report, say, options)
    finally:
        if stored is not None:
            stored.close()
    if not report.boards_ok:
        print("error: every board failed; nothing changed", file=sys.stderr)
        return RUN_FAILED

    with closing(PostingStore.open(store_path, read_only=args.dry_run)) as store:
        gone = store.save_fetch(fetched, args.today)
        active = [_with_text_pay(p, report) for p in store.active()]
        report.problems += store.problems
    report.active = len(active)
    report.gone = [
        f"{_line(p)} · your action: {decisions.action(p.uid) or 'not recognized'}"
        for p in gone
        if decisions.watched(p.uid)
    ]

    filters = config.filters
    report.result = apply_filters(active, filters, decisions.known())
    kept = report.result.kept
    if args.dry_run:
        print("### New matches (dry run; nothing saved)\n")
        for m in kept:
            print(f"- {_line(m.posting)} · {format_pay(m.posting)}")
        print()
        return OK

    verdicts = {}
    if filters.ai_pass.enabled and kept:
        profile = aipass.read_profile(args.home)
        report.profile = aipass.profile_summary(profile)
        ai = aipass.label_postings(
            [m.posting for m in kept], filters.ai_pass.question, filters.ai_pass.model, profile
        )
        verdicts = ai.verdicts
        report.ai_labels = Counter(v.label for v in verdicts.values())
        report.problems += ai.problems
    try:
        if decisions.add_column(UPDATED):
            report.notes.append(f"{DECISIONS_PATH}: added an '{UPDATED}' column")
        if verdicts and decisions.add_column(AI_GAPS):
            report.notes.append(f"{DECISIONS_PATH}: added an '{AI_GAPS}' column")
        decisions.append((m.posting for m in kept), args.today, verdicts)
    except DecisionsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return RUN_FAILED
    return OK


def _line(posting: Posting) -> str:
    title = plain_line(posting.title)
    company = plain_line(posting.company, 100)
    return f"{title} · {company} · {posting.uid} · {plain_line(posting.url, 300)}"


def _review(home: Path, report: ReviewReport) -> int:
    config_dir = home / "config"
    if not config_dir.is_dir():
        print(
            f"error: no personal config in {config_dir}; run `python -m jobscouter init` first",
            file=sys.stderr,
        )
        return SETUP_ERROR
    config = load_config(config_dir)
    report.problems += config.notes
    ai_pass = config.filters.ai_pass
    decisions = Decisions.load(home / DECISIONS_PATH)
    report.problems += decisions.problems
    marked = decisions.marked_for_review()
    report.marked = len(marked)
    if not marked:
        return OK
    if not decisions.has_columns("ai_label", "ai_reason"):
        print(
            f"error: {DECISIONS_PATH} needs ai_label and ai_reason columns to save reviews",
            file=sys.stderr,
        )
        return SETUP_ERROR

    postings = []
    store_path = home / STORE_PATH
    with closing(PostingStore.open(store_path, read_only=True)) as store:
        for uid in marked:
            posting = store.get(uid) if store_path.exists() else None
            if posting is None:
                report.problems.append(f"{uid} is not in the postings store; left as '{REVIEW_ME}'")
            else:
                postings.append(posting)
        report.problems += store.problems
    profile = aipass.read_profile(home)
    report.profile = aipass.profile_summary(profile)
    notes = {uid: (decisions.row(uid) or {}).get("notes", "") for uid in marked}
    ai = aipass.label_postings(postings, ai_pass.question, ai_pass.model, profile, notes)
    report.problems += ai.problems

    decisions.refresh()
    changes = {}
    for uid, verdict in ai.verdicts.items():
        now = decisions.action(uid)
        if now == REVIEW_ME:
            changes[uid] = {
                "action": REVIEWED,
                "ai_label": verdict.label,
                AI_GAPS: gaps_cell(verdict.gaps),
                "ai_reason": csv_safe(verdict.reason),
            }
        elif now:
            report.problems.append(f"{uid} changed to '{now}' during the review; label not saved")
        else:
            report.problems.append(f"{uid} changed during the review; label not saved")
    try:
        if changes:
            decisions.add_column(UPDATED)
            if decisions.add_column(AI_GAPS):
                report.notes.append(f"{DECISIONS_PATH}: added an '{AI_GAPS}' column")
        decisions.update(changes, today=date.today().isoformat())
    except DecisionsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return RUN_FAILED
    report.labels = Counter(c["ai_label"] for c in changes.values())
    return RUN_FAILED if ai.problems else OK


def _off(watchlist: Watchlist) -> frozenset[str]:
    # Sources that are off by default and not turned on (ADR 0022).
    return frozenset() if watchlist.use_smartrecruiters else frozenset({"smartrecruiters"})


def _boards(watchlist: Watchlist) -> list[tuple[str, str]]:
    off = _off(watchlist)
    return [(s, slug) for s in SOURCES if s not in off for slug in getattr(watchlist, s)]


def _off_notes(watchlist: Watchlist) -> list[str]:
    if watchlist.use_smartrecruiters or not watchlist.smartrecruiters:
        return []
    count = len(watchlist.smartrecruiters)
    return [
        f"{count} SmartRecruiters boards skipped; to read them, {links.TURN_ON['smartrecruiters']}"
    ]


def _progress_printer(enabled: bool) -> Callable[[str], None]:
    def say(text: str) -> None:
        if enabled:
            print(f"progress: {text}", file=sys.stderr, flush=True)

    return say


def _discover(home: Path, config: Config, report: Report, say: Callable[[str], None]) -> Watchlist:
    session = requests.Session()
    say("checking Kaggle for a new version")
    try:
        version = kaggle.latest_version(session)
        if kaggle.last_checked(home) == version:
            report.kaggle = f"version {version} already checked"
            return config.watchlist
        kaggle.require_pyarrow()
        path = home / kaggle.DOWNLOAD_PATH
        try:
            kaggle.download(session, path, say)
            say("reading the Kaggle file")
            found = kaggle.candidates(path, config.filters)
        finally:
            path.unlink(missing_ok=True)
        ruled_out = BoardList.load(home / BOARDS_PATH).ruled_out()
    except (KaggleError, BoardsError, OSError) as exc:
        report.problems.append(f"Kaggle: {exc}")
        return config.watchlist
    new, additions, texts = _check_new_boards(found, config.watchlist, ruled_out, session, say)
    try:
        add_boards(home / "config" / WATCHLIST_FILE, additions)
        kaggle.remember(home, version)
        watchlist = load_watchlist(home / "config")
    except (OSError, WatchlistEditError, ConfigError) as exc:
        report.problems.append(f"Kaggle: couldn't save the new boards ({exc})")
        return config.watchlist
    report.kaggle_added = texts
    report.kaggle = (
        f"version {version}: {len(found)} boards fit, {len(new)} new, {len(texts)} added"
    )
    return watchlist


def _discover_cargo(
    home: Path, config: Config, report: Report, say: Callable[[str], None], today: str
) -> Watchlist:
    session = requests.Session()
    say("checking Cargo's job board")
    try:
        page = cargo.parse(cargo.fetch_page(session))
        state = cargo.last_checked(home)
        if state.get("updated") == page.updated:
            report.cargo = f"update of {page.updated} already checked"
            return config.watchlist
        ruled_out = BoardList.load(home / BOARDS_PATH).ruled_out()
    except (CargoError, BoardsError, OSError) as exc:
        report.problems.append(f"Cargo: {exc}")
        return config.watchlist
    seen = cargo.seen_links(state)
    fits = [r for r in cargo.fitting(page.rows, config.filters) if r.url not in seen]
    placed = cargo.place(fits, ruled_out, session, say)
    found = placed.boards
    new, additions, texts = _check_new_boards(found, config.watchlist, ruled_out, session, say)
    try:
        add_boards(home / "config" / WATCHLIST_FILE, additions)
        listed = cargo.save_unplaced(home, placed.unplaced, today)
        cargo.remember(home, page.updated, seen | {r.url for r in fits})
        watchlist = load_watchlist(home / "config")
    except (OSError, WatchlistEditError, ConfigError) as exc:
        report.problems.append(f"Cargo: couldn't save what it found ({exc})")
        return config.watchlist
    report.cargo_added = texts
    report.cargo = (
        f"update of {page.updated}: {len(fits)} new jobs fit, {len(found)} boards, "
        f"{len(new)} new, {len(texts)} added; {listed} jobs listed in {cargo.UNPLACED_PATH}"
    )
    return watchlist


def _check_new_boards(
    found: list[tuple[str, str]],
    watchlist: Watchlist,
    ruled_out: Mapping[tuple[str, str], str],
    session: requests.Session,
    say: Callable[[str], None],
) -> tuple[list[tuple[str, str]], dict[str, list[str]], list[str]]:
    # Live-checks boards not yet watched or ruled out; returns them, the additions and the lines.
    watched = {(s, slug.lower()) for s in SOURCES for slug in getattr(watchlist, s)}
    new = [
        (source, slug)
        for source, slug in found
        if (source, slug.lower()) not in watched and (source, slug.lower()) not in ruled_out
    ]
    additions: dict[str, list[str]] = {}
    texts = []
    for number, (source, slug) in enumerate(new, start=1):
        say(f"checking new board {number} of {len(new)}")
        link = links.Link(f"{source}:{slug}", links.BOARD, source, slug)
        checked = links.check(link, watched, ruled_out, session, _off(watchlist))
        if checked.add is not None:
            additions.setdefault(checked.add[0], []).append(checked.add[1])
            texts.append(checked.text)
    return new, additions, texts


def _fetch_all(
    boards: list[tuple[str, str]],
    report: Report,
    say: Callable[[str], None],
    options: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, list[Posting]]:
    session = requests.Session()
    fetched: dict[str, list[Posting]] = {}
    for number, (source, slug) in enumerate(boards, start=1):
        say(f"board {number} of {len(boards)}")
        board = f"{source}:{slug}"
        if source in report.rate_limited:
            report.rate_limited[source] += 1
            continue
        extra = (options or {}).get(source, {})
        try:
            fetched[board] = SOURCES[source](slug, session=session, **extra)
        except RateLimited as exc:
            log.warning("%s", exc)
            report.boards_failed.append((board, str(exc)))
            report.rate_limited[source] = 0
            if isinstance(exc, Challenged):
                report.challenged.add(source)
            continue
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
