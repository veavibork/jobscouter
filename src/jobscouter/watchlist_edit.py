"""Add boards to watchlist.yml without touching anything else in it (ADR 0019)."""

import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import yaml

from jobscouter.config import Watchlist

BOM = "﻿"
_BLOCK_ITEM = re.compile(r"^(\s+)-\s")
_EMPTY_OR_COMMENT = re.compile(r"^\s*(#.*)?$")


class WatchlistEditError(Exception):
    """Raised when watchlist.yml can't be edited safely; nothing was written."""


def add_boards(path: Path, additions: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    raw = path.read_bytes().decode("utf-8")
    bom = raw.startswith(BOM)
    text = raw.removeprefix(BOM)
    before = _parse(text, path, additions)
    added: dict[str, list[str]] = {}
    for source, slugs in additions.items():
        have = {s.lower() for s in getattr(before, source)}
        for slug in slugs:
            if slug.lower() not in have:
                have.add(slug.lower())
                added.setdefault(source, []).append(slug)
    if not added:
        return {}
    newline = "\r\n" if "\r\n" in text else "\n"
    edited = text
    try:
        for source, slugs in added.items():
            edited = _add(edited, source, [_scalar(s) for s in slugs], newline)
        after = _parse(edited, path, additions)
    except WatchlistEditError:
        raise _by_hand(path, added) from None
    expected = before.model_copy(
        update={s: list(getattr(before, s)) + added.get(s, []) for s in added}
    )
    if after != expected:
        raise _by_hand(path, added)
    _write(path, (BOM if bom else "") + edited)
    return added


def _parse(text: str, path: Path, additions: Mapping[str, Sequence[str]]) -> Watchlist:
    try:
        return Watchlist.model_validate(yaml.safe_load(text) or {})
    except (yaml.YAMLError, ValueError) as exc:
        raise WatchlistEditError(f"{path.name}: can't read it ({exc})") from None


def _add(text: str, source: str, items: list[str], newline: str) -> str:
    lines = text.splitlines(keepends=True)
    key = re.compile(rf"^{re.escape(source)}\s*:(.*)$")
    for i, line in enumerate(lines):
        match = key.match(line.rstrip("\r\n"))
        if match:
            return "".join(_add_at(lines, i, match.group(1), source, items, newline))
    end = "" if not text or text.endswith(("\n", "\r")) else newline
    return f"{text}{end}{source}: [{', '.join(items)}]{newline}"


def _add_at(
    lines: list[str], i: int, rest: str, source: str, items: list[str], newline: str
) -> list[str]:
    if "&" in rest.split("#", 1)[0] or "!" in rest.split("#", 1)[0]:
        raise WatchlistEditError(f"{source} uses YAML anchors or tags")
    value = rest.split("#", 1)[0].strip()
    if value.startswith("["):
        return _add_to_flow(lines, i, items)
    if value:
        raise WatchlistEditError(f"{source} isn't a plain list")
    last = i
    for j in range(i + 1, len(lines)):
        if _BLOCK_ITEM.match(lines[j]):
            last = j
        elif not _EMPTY_OR_COMMENT.match(lines[j]):
            break
    if last == i:
        raise WatchlistEditError(f"{source} has no list items")
    indent = _BLOCK_ITEM.match(lines[last]).group(1)
    ending = "" if lines[last].endswith(("\n", "\r")) else newline
    new = [
        f"{ending}{indent}- {item}{newline}" if k == 0 else f"{indent}- {item}{newline}"
        for k, item in enumerate(items)
    ]
    return lines[: last + 1] + new + lines[last + 1 :]


def _add_to_flow(lines: list[str], i: int, items: list[str]) -> list[str]:
    code = [line.split("#", 1)[0] for line in lines]
    end = next((j for j in range(i, len(lines)) if "]" in code[j]), None)
    if end is None:
        raise WatchlistEditError("list has no closing bracket")
    close = code[end].index("]")
    inside = "".join(code[i:end]) + code[end][:close]
    empty = not inside[inside.index("[") + 1 :].strip()
    joined = ", ".join(items)
    before = code[end][:close].rstrip()
    added = before + (joined if empty or before.endswith("[") else ", " + joined)
    lines[end] = added + lines[end][close:]
    return lines


def _scalar(slug: str) -> str:
    return slug if yaml.safe_load(slug) == slug else f'"{slug}"'


def _by_hand(path: Path, added: Mapping[str, list[str]]) -> WatchlistEditError:
    wanted = "; ".join(f"{source}: {', '.join(slugs)}" for source, slugs in added.items())
    return WatchlistEditError(
        f"{path.name}: couldn't add the boards safely, so nothing was changed. "
        f"Add them by hand: {wanted}"
    )


def _write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
