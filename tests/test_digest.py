import csv
import re

import pytest

from jobscouter.aipass import Verdict
from jobscouter.digest import (
    escape_md,
    format_pay,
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
        ((usd(10000, 12000, guessed=True),), "$10,000–$12,000/yr"),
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


def lines_for(body: str, n: int) -> tuple[str, str]:
    lines = body.splitlines()
    first = next(i for i, line in enumerate(lines) if f"](https://example.com/jobs/{n})" in line)
    return lines[first], lines[first + 1]


def test_heading_counts_all_new_matches():
    body = render([match(1), match(2)], TODAY, max_items=1)
    assert body.startswith("# jobscouter: 2 new (2026-12-07)\n")


def test_each_posting_is_two_lines_with_no_checkboxes():
    body = render([match(1), match(2)], TODAY, max_items=50)
    first, second = lines_for(body, 1)
    assert first.startswith("**1. [")
    assert first.endswith("  ")
    assert "[ ]" not in body
    assert "<!--" not in body


def test_first_line_links_title_and_company():
    item = match(1, company_url="https://job-boards.greenhouse.io/example-co")
    first, _ = lines_for(render([item], TODAY, max_items=50), 1)
    assert "](https://job-boards.greenhouse.io/example-co)" in first
    assert "Data Analyst" in visible(first)
    assert "Example Co" in visible(first)


def test_company_without_url_is_plain_text():
    first, _ = lines_for(render([match(1)], TODAY, max_items=50), 1)
    assert first.count("](") == 1


def test_second_line_has_pay_location_and_verdict():
    _, second = lines_for(render([match(1)], TODAY, max_items=50), 1)
    text = visible(second)
    assert "$100,000–$120,000/yr" in text
    assert "Remote, United States" in text
    assert text.endswith("· US")


def test_items_sorted_by_pay_with_unlisted_last():
    items = [match(1, best=None), match(2, best=150000), match(3, best=200000)]
    body = render(items, TODAY, max_items=50)
    order = [body.index(f"jobs/{n})") for n in (3, 2, 1)]
    assert order == sorted(order)


def test_overflow_is_pointed_to_csv():
    body = render([match(n) for n in range(1, 6)], TODAY, max_items=3)
    assert body.count("](https://example.com/jobs/") == 3
    assert "2 more in `latest.csv`" in body


def test_uncertainty_is_shown_on_second_line():
    item = match(
        location="Remote",
        flags=(Flag.PAY_INTERVAL_GUESSED, Flag.LOCATION_UNCLEAR),
        pay=(usd(10000, 12000, guessed=True),),
    )
    _, second = lines_for(render([item], TODAY, max_items=50), 1)
    assert "location unclear" in visible(second)
    assert "pay interval unclear" in visible(second)


def test_unlisted_pay_reads_naturally():
    item = match(pay=(), best=None, flags=(Flag.PAY_NOT_LISTED,))
    _, second = lines_for(render([item], TODAY, max_items=50), 1)
    assert "pay not listed" in visible(second)


def test_title_link_is_encoded():
    item = match(url="https://example.com/jobs/1?a=(b)&c=<d>")
    assert "](https://example.com/jobs/1?a=%28b%29&c=%3Cd%3E)" in render([item], TODAY, 50)


def test_injected_markdown_in_title_stays_text():
    evil = "Analyst\n# Heading ![x](https://evil.example/p.png) <img src=x>"
    body = render([match(1, title=evil, company=evil)], TODAY, max_items=50)
    assert "\n# Heading" not in body
    assert "![" not in body
    assert not re.search(r"(?<!\\)<", body)


# AI labels


def test_ai_label_and_reason_follow_the_posting():
    verdicts = {"greenhouse:1": Verdict("good fit", "Hands-on SQL work.")}
    body = render([match(1)], TODAY, max_items=50, verdicts=verdicts)
    lines = body.splitlines()
    second_index = lines.index(lines_for(body, 1)[1])
    assert visible(lines[second_index + 1]) == "AI: good fit. Hands-on SQL work."


def test_no_ai_line_without_a_label():
    body = render([match(1)], TODAY, max_items=50, verdicts={})
    assert "AI:" not in body


def test_probably_skip_goes_in_its_own_section_after_the_rest():
    verdicts = {
        "greenhouse:1": Verdict("probably skip", "Sales role."),
        "greenhouse:2": Verdict("maybe", "Unclear."),
    }
    items = [match(1, best=300000), match(2, best=100000), match(3, best=None)]
    body = render(items, TODAY, max_items=50, verdicts=verdicts)
    section = body.index("## Probably skip (AI)")
    assert body.index("jobs/2)") < section
    assert body.index("jobs/3)") < section
    assert body.index("jobs/1)") > section
    assert body.startswith("# jobscouter: 3 new")


def test_cap_counts_probably_skip_last():
    verdicts = {"greenhouse:1": Verdict("probably skip", "Sales role.")}
    items = [match(1, best=300000), match(2, best=100000)]
    body = render(items, TODAY, max_items=1, verdicts=verdicts)
    assert "jobs/2)" in body
    assert "jobs/1)" not in body
    assert "1 more in `latest.csv`" in body


def test_ai_reason_is_escaped():
    verdicts = {"greenhouse:1": Verdict("maybe", "[x](https://evil.example) <b>")}
    body = render([match(1)], TODAY, max_items=50, verdicts=verdicts)
    assert "](https://evil.example)" not in body
    assert "<b>" not in body


def test_csv_has_ai_columns(tmp_path):
    path = tmp_path / "latest.csv"
    verdicts = {"greenhouse:1": Verdict("maybe", "-Unclear")}
    write_csv([match(1), match(2)], path, verdicts)
    first, second = csv.DictReader(path.open(encoding="utf-8"))
    assert (first["ai_label"], first["ai_reason"]) == ("maybe", "'-Unclear")
    assert (second["ai_label"], second["ai_reason"]) == ("", "")


# Gone from boards


def test_no_gone_section_when_nothing_left():
    assert "Gone from boards" not in render([match(1)], TODAY, max_items=50)


def test_gone_postings_are_listed_with_the_users_action():
    gone = [(match(7).posting, "will apply"), (match(8, title="Analyst").posting, None)]
    body = render([match(1)], TODAY, max_items=50, gone=gone)
    section = body[body.index("## Gone from boards") :]
    assert "](https://example.com/jobs/7)" in section
    assert "your action: will apply" in visible(section)
    assert "your action: not recognized" in visible(section)
    assert "](https://example.com/jobs/1)" not in section


def test_gone_only_digest_still_has_the_heading():
    body = render([], TODAY, max_items=50, gone=[(match(7).posting, "interviewing")])
    assert body.startswith("# jobscouter: 0 new (2026-12-07)\n")
    assert "## Gone from boards" in body


def test_gone_titles_are_escaped():
    evil = match(7, title="[x](https://evil.example) <b>").posting
    body = render([], TODAY, max_items=50, gone=[(evil, "will apply")])
    assert "](https://evil.example)" not in body
    assert "<b>" not in body


# CSV


def test_csv_has_all_rows_and_columns(tmp_path):
    path = tmp_path / "results" / "latest.csv"
    write_csv([match(1), match(2, pay=(), best=None, flags=(Flag.PAY_NOT_LISTED,))], path)
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert [r["uid"] for r in rows] == ["greenhouse:1", "greenhouse:2"]
    assert rows[0]["pay"] == "$100,000–$120,000/yr"
    assert rows[1]["flags"] == "pay not listed"
    assert set(rows[0]) == {
        "uid", "title", "company", "pay", "best_annual", "location", "posted", "source", "url",
        "flags", "ai_label", "ai_reason",
    }  # fmt: skip


def test_csv_includes_posted_date(tmp_path):
    path = tmp_path / "latest.csv"
    write_csv([match(1, posted="2026-11-30")], path)
    assert next(csv.DictReader(path.open(encoding="utf-8")))["posted"] == "2026-11-30"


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


def test_verdict_uses_country_code_when_text_is_unclear():
    body = render([match(1, location="London", country="GB")], TODAY, max_items=50)
    _, second = lines_for(body, 1)
    assert visible(second).endswith("· outside US")
