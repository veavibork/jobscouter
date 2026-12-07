"""Command line entry point: `python -m jobscouter run`."""

import argparse
import io
import logging
import os
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import requests

from jobscouter.config import ConfigError, Watchlist, load_config
from jobscouter.cycle import close_issues, collect_decisions, publish
from jobscouter.digest import render
from jobscouter.filters import FilterResult, apply_filters
from jobscouter.github import GitHub, GitHubError
from jobscouter.paytext import with_text_pay
from jobscouter.posting import Posting
from jobscouter.sources import SourceError, ashby, greenhouse, lever
from jobscouter.state import State, StateError

OK, RUN_FAILED, SETUP_ERROR = 0, 1, 2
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
    pay_from_text: int = 0
    result: FilterResult | None = None
    issue: int | None = None
    closed: list[int] = field(default_factory=list)
    attention_pending: int = 0
    notes: list[str] = field(default_factory=list)

    def markdown(self) -> str:
        lines = [f"## jobscouter run {self.today}", ""]
        lines.append(
            f"- Boards fetched: {len(self.boards_ok)} ok, {len(self.boards_failed)} failed"
        )
        lines.append(f"- Postings fetched: {self.fetched}")
        lines.append(f"- Pay read from description: {self.pay_from_text}")
        if self.result is not None:
            drops = Counter(d.rule for d in self.result.dropped)
            lines.append(f"- New matches: {len(self.result.kept)}")
            if drops:
                lines.append("- Dropped: " + ", ".join(f"{r} {n}" for r, n in drops.most_common()))
        if self.issue:
            lines.append(f"- Opened digest issue #{self.issue}")
        if self.closed:
            lines.append("- Closed: " + ", ".join(f"#{n}" for n in self.closed))
        if self.attention_pending:
            lines.append(
                f"- Waiting for the next digest: {self.attention_pending} attention item(s)"
            )
        lines += [f"- {n}" for n in self.notes]
        if self.unsupported:
            lines += ["", "### Not supported yet (skipped)", ""]
            lines += [f"- {u}" for u in self.unsupported]
        if self.boards_failed:
            lines += ["", "### Failed boards", ""]
            lines += [f"- `{board}`: {reason}" for board, reason in self.boards_failed]
        return "\n".join(lines) + "\n"


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    github_factory: Callable[[Mapping[str, str]], GitHub] | None = GitHub.from_env,
) -> int:
    env = os.environ if env is None else env
    _use_utf8_output()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    args = _parse(argv)
    report = Report(today=args.today)
    try:
        code = _run(args, env, github_factory, report)
    except (ConfigError, StateError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        code = SETUP_ERROR
    except GitHubError as exc:
        print(f"error: GitHub: {exc}", file=sys.stderr)
        code = RUN_FAILED
    _write_summary(env, report)
    print(report.markdown())
    return code


def _use_utf8_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="jobscouter")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="fetch, filter, and publish today's digest")
    run.add_argument("--config", type=Path, default=Path("config"))
    run.add_argument("--state", type=Path, default=Path("state"))
    run.add_argument("--results", type=Path, default=Path("results/latest.csv"))
    run.add_argument("--today", default=date.today().isoformat())
    run.add_argument("--dry-run", action="store_true", help="print the digest; change nothing")
    args = parser.parse_args(argv)
    date.fromisoformat(args.today)
    return args


def _run(args, env, github_factory, report: Report) -> int:
    config = load_config(args.config)
    boards = _boards(config.watchlist, report)
    if not boards:
        supported = ", ".join(SOURCES)
        print(
            f"error: watchlist has no boards for a supported source ({supported})", file=sys.stderr
        )
        return SETUP_ERROR

    gh = None
    if not args.dry_run:
        gh = github_factory(env)
        repo = gh.get_repo()
        if repo.get("is_template"):
            report.notes.append("This is the template repo; nothing to do.")
            return OK
        if not repo.get("private") and env.get("JOBSCOUTER_ALLOW_PUBLIC") != "true":
            print(
                "error: this repo is public, so your results and decisions would be public. "
                "Make it private, or set JOBSCOUTER_ALLOW_PUBLIC=true to run anyway.",
                file=sys.stderr,
            )
            return SETUP_ERROR

    state = State.load(args.state)
    postings = _fetch_all(boards, report)
    if not report.boards_ok:
        print("error: every board failed; nothing published or changed", file=sys.stderr)
        return RUN_FAILED

    filters = config.filters
    if args.dry_run:
        report.result = apply_filters(postings, filters, state.known_uids())
        title, body = render(
            report.result.kept, args.today, state.attention, filters.digest.max_items
        )
        print(f"# {title}\n\n{body}")
        return OK

    to_close = collect_decisions(gh, state, args.today)
    state.touch(postings, args.today)
    report.result = apply_filters(postings, filters, state.known_uids())
    report.issue = publish(
        gh, state, report.result.kept, args.today, filters.digest.max_items, args.results
    )
    report.attention_pending = len(state.attention)
    state.save(args.state)
    close_issues(gh, to_close)
    report.closed = to_close
    return OK


def _boards(watchlist: Watchlist, report: Report) -> list[tuple[str, str]]:
    boards = [(src, slug) for src in SOURCES for slug in getattr(watchlist, src)]
    for name, step in NOT_YET.items():
        value = getattr(watchlist, name)
        if value:
            report.unsupported.append(f"{name}: arrives in KICKOFF {step}")
    return boards


def _fetch_all(boards: list[tuple[str, str]], report: Report) -> list[Posting]:
    session = requests.Session()
    postings: list[Posting] = []
    for source, slug in boards:
        try:
            found = SOURCES[source](slug, session=session)
        except SourceError as exc:
            log.warning("%s", exc)
            report.boards_failed.append((f"{source}:{slug}", str(exc)))
            continue
        report.boards_ok.append(f"{source}:{slug}")
        for posting in found:
            enriched = with_text_pay(posting)
            report.pay_from_text += enriched is not posting
            postings.append(enriched)
    report.fetched = len(postings)
    return postings


def _write_summary(env: Mapping[str, str], report: Report) -> None:
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(report.markdown())
