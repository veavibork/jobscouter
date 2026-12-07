import pytest

from jobscouter.formatting import csv_safe, format_pay, plain_line
from jobscouter.posting import Pay, PayInterval, Posting


def usd(low, high, interval=PayInterval.YEAR, label="", guessed=False, currency="USD"):
    return Pay(
        min=low, max=high, currency=currency, interval=interval, label=label,
        interval_guessed=guessed,
    )  # fmt: skip


def posting(pay=()) -> Posting:
    return Posting(
        source="greenhouse",
        source_id="1",
        company="Example Co",
        title="Data Analyst",
        url="https://example.com/jobs/1",
        location="Remote, United States",
        remote=True,
        description="",
        pay=pay,
    )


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
    assert format_pay(posting(pay)) == expected


def test_format_pay_lists_several_ranges_and_caps_them():
    pays = tuple(usd(100000 + i, 200000, label=f"Zone {i}") for i in range(5))
    text = format_pay(posting(pays))
    assert text.count("$") == 6
    assert text.endswith("+2 more")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('=HYPERLINK("http://x")', '\'=HYPERLINK("http://x")'),
        ("+cmd", "'+cmd"),
        ("-1", "'-1"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\tx", "'\tx"),
        ("Data Analyst", "Data Analyst"),
        ("", ""),
    ],
)
def test_csv_safe_neutralizes_spreadsheet_formulas(raw, expected):
    assert csv_safe(raw) == expected


def test_plain_line_drops_control_characters():
    assert plain_line("Analyst\x1b[31m red\x07 ‮evil") == "Analyst[31m red evil"


def test_plain_line_flattens_whitespace():
    assert plain_line("a\nb\r\nc\t  d ") == "a b c d"


def test_plain_line_cuts_long_text():
    out = plain_line("x" * 500, limit=20)
    assert len(out) == 20
    assert out.endswith("…")
