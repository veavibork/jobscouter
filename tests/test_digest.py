import csv
import re

import pytest

from jobscouter.digest import (
    DIGEST_MARKER,
    MAX_BODY_CHARS,
    escape_md,
    format_pay,
    parse_checks,
    render,
    write_csv,
)
from jobscouter.filters import Flag, Match
from jobscouter.posting import Pay, PayInterval, Posting

TODAY = "2026-12-07"
WJ = "⁠"


def usd(low, high, interval=PayInterval.YEAR, label="", guessed=False, currency="USD"):
    return Pay(
        min=low, max=high, currency=currency, interval=interval, label=label,
        interval_guessed=guessed,
    )  # fmt: skip


def match(n=1, title="Data Analyst", pay=None, best=120000, flags=(), **kw) -> Match:
    fields = {
        "source": "greenhouse",
        "source_id": str(n),
        "company": "Example Co",
        "title": title,
        "url": f"https://example.com/jobs/{n}",
        "location": "Remote, United States",
        "remote": True,
        "description": "",
        "pay": pay if pay is not None else (usd(100000, 120000),),
    }
    fields.update(kw)
    return Match(Posting(**fields), tuple(flags), best)


def visible(text: str) -> str:
    return text.replace(WJ, "").replace("\\", "")


# Escaping


@pytest.mark.parametrize(
    ("raw", "forbidden"),
    [
        ("Ping @octocat", r"@[A-Za-z]"),
        ("See #3", r"#\d"),
        ("See GH-3", r"GH-\d"),
        ("owner/repo#3", r"#\d"),
        ("[x](https://evil.example)", r"\]\("),
        ("![i](https://evil.example/p.png)", r"!\["),
        ("<b>bold</b>", r"<b>"),
        ("**bold**", r"(?<!\\)\*\*"),
        ("https://evil.example", r"https://"),
        ("www.evil.example", r"www\."),
        (":+1:", r"(?<!\\):\+1(?<!\\):"),
    ],
)
def test_escape_neutralizes_markdown(raw, forbidden):
    assert not re.search(forbidden, escape_md(raw))


def test_escape_keeps_text_readable():
    raw = "Sr. Engineer (AI/ML) - R&D @ Acme #1"
    assert visible(escape_md(raw)) == raw


def test_escape_flattens_line_breaks():
    assert "\n" not in escape_md("a\nb\r\nc\td")
    assert visible(escape_md("a\nb\r\nc\td")) == "a b c d"


def test_escape_truncates():
    out = visible(escape_md("x" * 500, limit=20))
    assert out == "x" * 19 + "…"


# Pay text


@pytest.mark.parametrize(
    ("pay", "expected"),
    [
        ((usd(115200, 162000),), "$115,200–$162,000/yr"),
        ((usd(45, 50.5, PayInterval.HOUR),), "$45–$50.50/hr"),
        ((usd(None, 90000),), "up to $90,000/yr"),
        ((usd(95000, None),), "from $95,000/yr"),
        ((usd(9000, 9000, PayInterval.MONTH),), "$9,000/mo"),
        ((usd(10000, 12000, guessed=True),), "$10,000–$12,000/yr (interval guessed)"),
        ((usd(1, 2, label="US Zone A"),), "$1–$2/yr (US Zone A)"),
        ((usd(1, 2, currency="EUR"),), "not listed in USD"),
        ((), "not listed"),
    ],
)
def test_format_pay(pay, expected):
    assert visible(format_pay(match(pay=pay).posting)) == expected


def test_format_pay_lists_several_ranges_and_caps_them():
    pays = tuple(usd(100000 + i, 200000, label=f"Zone {i}") for i in range(5))
    text = visible(format_pay(match(pay=pays).posting))
    assert text.count("$") == 6
    assert text.endswith("+2 more")


# Rendering


def test_title_counts_all_new_matches():
    title, _ = render([match(1), match(2)], TODAY, attention=[], max_items=1)
    assert title == "jobscouter: 2 new (2026-12-07)"


def test_body_has_marker_and_two_checkboxes_per_posting():
    _, body = render([match(1), match(2)], TODAY, attention=[], max_items=50)
    assert DIGEST_MARKER in body
    assert body.count("- [ ] applied <!-- jobscouter:applied:greenhouse:1 -->") == 1
    assert body.count("- [ ] skip <!-- jobscouter:skip:greenhouse:1 -->") == 1
    assert body.count("- [ ] ") == 4


def test_items_sorted_by_pay_with_unlisted_last():
    items = [match(1, best=None), match(2, best=150000), match(3, best=200000)]
    _, body = render(items, TODAY, attention=[], max_items=50)
    order = [body.index(f"greenhouse:{n} -->") for n in (3, 2, 1)]
    assert order == sorted(order)


def test_overflow_is_pointed_to_csv():
    _, body = render([match(n) for n in range(1, 6)], TODAY, attention=[], max_items=3)
    assert body.count("- [ ] applied") == 3
    assert "2 more in `results/latest.csv`" in body


def test_flags_are_shown():
    item = match(flags=(Flag.PAY_NOT_LISTED, Flag.LOCATION_UNCLEAR), pay=(), best=None)
    _, body = render([item], TODAY, attention=[], max_items=50)
    assert "pay not listed" in visible(body)
    assert "location unclear" in visible(body)


def test_link_is_encoded_and_fixed_text():
    item = match(url="https://example.com/jobs/1?a=(b)&c=<d>")
    _, body = render([item], TODAY, attention=[], max_items=50)
    assert "[View posting](https://example.com/jobs/1?a=%28b%29&c=%3Cd%3E)" in body


def test_attention_section_is_escaped():
    notes = [{"uid": "greenhouse:1", "title": "@octocat role", "message": "both boxes ticked"}]
    _, body = render([match()], TODAY, attention=notes, max_items=50)
    assert "Needs your attention" in body
    assert "@octocat" not in body


def test_body_stays_under_github_limit():
    items = [match(n, title="T" * 300, company="C" * 300) for n in range(1, 400)]
    _, body = render(items, TODAY, attention=[], max_items=400)
    assert len(body) <= MAX_BODY_CHARS
    assert "more in `results/latest.csv`" in body


# Reading ticked boxes


def tick(body: str, uid: str, which: str, mark: str = "x") -> str:
    return body.replace(
        f"- [ ] {which} <!-- jobscouter:{which}:{uid} -->",
        f"- [{mark}] {which} <!-- jobscouter:{which}:{uid} -->",
    )


def test_round_trip_ticks():
    _, body = render([match(1), match(2), match(3)], TODAY, attention=[], max_items=50)
    body = tick(body, "greenhouse:1", "applied")
    body = tick(body, "greenhouse:2", "skip", mark="X")
    body = tick(tick(body, "greenhouse:3", "applied"), "greenhouse:3", "skip")
    assert parse_checks(body) == {
        "greenhouse:1": {"applied"},
        "greenhouse:2": {"skipped"},
        "greenhouse:3": {"applied", "skipped"},
    }


def test_unticked_body_has_no_decisions():
    _, body = render([match(1)], TODAY, attention=[], max_items=50)
    assert parse_checks(body) == {}


def test_crlf_bodies_are_parsed():
    _, body = render([match(1)], TODAY, attention=[], max_items=50)
    body = tick(body, "greenhouse:1", "applied").replace("\n", "\r\n")
    assert parse_checks(body) == {"greenhouse:1": {"applied"}}


def test_injected_checkbox_in_title_cannot_fake_a_decision():
    evil = "Analyst\n- [x] applied <!-- jobscouter:applied:greenhouse:999 -->"
    _, body = render([match(1, title=evil, company=evil)], TODAY, attention=[], max_items=50)
    assert parse_checks(body) == {}
    assert "<!-- jobscouter:applied:greenhouse:999" not in body


# CSV


def test_csv_has_all_rows_and_columns(tmp_path):
    path = tmp_path / "results" / "latest.csv"
    write_csv([match(1), match(2, pay=(), best=None, flags=(Flag.PAY_NOT_LISTED,))], path)
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert [r["uid"] for r in rows] == ["greenhouse:1", "greenhouse:2"]
    assert rows[0]["pay"] == "$100,000–$120,000/yr"
    assert rows[1]["flags"] == "pay not listed"
    assert set(rows[0]) == {
        "uid", "title", "company", "pay", "best_annual", "location", "source", "url", "flags",
    }  # fmt: skip


def test_csv_neutralizes_spreadsheet_formulas(tmp_path):
    path = tmp_path / "latest.csv"
    write_csv([match(1, title='=HYPERLINK("http://x")', company="+cmd")], path)
    row = next(csv.DictReader(path.open(encoding="utf-8")))
    assert row["title"].startswith("'=")
    assert row["company"] == "'+cmd"


def test_empty_csv_still_has_header(tmp_path):
    path = tmp_path / "latest.csv"
    write_csv([], path)
    assert path.read_text(encoding="utf-8").startswith("uid,title,company")
