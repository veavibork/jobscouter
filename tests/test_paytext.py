import time

import pytest

from jobscouter.paytext import MAX_RANGES, TEXT_LABEL, find_pay, with_text_pay
from jobscouter.posting import Pay, PayInterval, Posting

YEAR, HOUR, WEEK, MONTH = PayInterval.YEAR, PayInterval.HOUR, PayInterval.WEEK, PayInterval.MONTH


def ranges(text: str) -> list[tuple]:
    return [(p.min, p.max, p.interval) for p in find_pay(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The base salary range for this role is $95,000 - $120,000.", (95000, 120000, YEAR)),
        ("Pay range: $25-35/HR. Travel is regional.", (25, 35, HOUR)),
        ("Reps earn $125k-$175k in their first year.", (125000, 175000, YEAR)),
        ("Compensation: $ 24.12 - $ 29.55 per hour", (24.12, 29.55, HOUR)),
        ("The pay range is $16.38 to $18.33 per hour, plus overtime.", (16.38, 18.33, HOUR)),
        ("Salary: $72,000.00 – $81,500.00 annually.", (72000, 81500, YEAR)),
        ("Our analysts earn between $40,300 and $49,868 annually.", (40300, 49868, YEAR)),
        ("Pay scale is $19.67 - $28.58 USD per hour.", (19.67, 28.58, HOUR)),
        ("Location based pay ranges: $77440 - $103250 in these states.", (77440, 103250, YEAR)),
        ("Hourly rate: $48/hour on W2.", (48, 48, HOUR)),
        ("Estimated weekly pay: $2,000", (2000, 2000, WEEK)),
        ("Salary is $4,500 per month.", (4500, 4500, MONTH)),
        ("Salary: $150-175K depending on experience", (150000, 175000, YEAR)),
        ("Pay: $24/hr-$27/hr based on experience", (24, 27, HOUR)),
        ("Salary: $17/hr. - $20/hr. DOE", (17, 20, HOUR)),
        ("Salary:  $50.00 USD Hourly - $56.00 USD Hourly", (50, 56, HOUR)),
        ("Base pay ranges from $115,000 per year to $135,000 per year.", (115000, 135000, YEAR)),
        ("The estimated salary range is $70,000 USD to $85,000 USD.", (70000, 85000, YEAR)),
        ("The U.S. pay range is $102,900 -- $190,200 annually.", (102900, 190200, YEAR)),
        ("Location: Hartford, CTSalary: $110,000 - $115,000 + Benefits", (110000, 115000, YEAR)),
        ("Title: Accounting ManagerCompensation: $120k-$150k + bonus", (120000, 150000, YEAR)),
        ("Apply NowWage:$18-$24Department:Clinical", (18, 24, HOUR)),
        ("An hourly/salary range of approximately $88,200 - $110,200.", (88200, 110200, YEAR)),
    ],
)
def test_finds_one_range(text, expected):
    assert ranges(text) == [expected]


def test_salary_followed_by_benefits_list_is_kept():
    text = "Salary - $90,000 - $130,000 + Health Insurance + 401k + PTO + Bonus"
    assert ranges(text) == [(90000, 130000, YEAR)]


def test_up_to_is_a_maximum():
    (pay,) = find_pay("Salary ranges up to $64,000.")
    assert (pay.min, pay.max) == (None, 64000)


@pytest.mark.parametrize(
    "text", ["The starting pay is $23.00 an hour.", "Salary: starts at $23.00 an hour"]
)
def test_starting_at_is_a_minimum(text):
    (pay,) = find_pay(text)
    assert (pay.min, pay.max, pay.interval) == (23, None, HOUR)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Minimum Salary: $11.00  Maximum Salary: $13.75  Benefits", (11, 13.75, HOUR)),
        ("Hiring Minimum: $20.04  Hiring Maximum: $23.43", (20.04, 23.43, HOUR)),
        (
            "Base pay ranges from $134,500/year in our lowest market up to $261,500/year in "
            "our highest market.",
            (134500, 261500, YEAR),
        ),
    ],
)
def test_labelled_minimum_and_maximum_are_one_range(text, expected):
    assert ranges(text) == [expected]


def test_starting_at_counts_as_pay():
    (pay,) = find_pay("Certified teachers starting at $58,000.")
    assert (pay.min, pay.max) == (58000, None)


def test_every_range_is_kept():
    text = (
        "Pay ranges may differ by location. Washington: $23.35-$24.30 hourly. "
        "Colorado: $18.55 hourly. New York: $25.00-$27.10 hourly."
    )
    assert ranges(text) == [
        (23.35, 24.30, HOUR),
        (18.55, 18.55, HOUR),
        (25.00, 27.10, HOUR),
    ]


def test_duplicate_ranges_are_merged():
    text = "Salary: $95,000 - $120,000. Again, the salary is $95,000 - $120,000."
    assert len(find_pay(text)) == 1


def test_ranges_are_capped():
    text = " ".join(f"Pay: ${n},000 - ${n + 1},000 per year." for n in range(40, 80))
    assert len(find_pay(text)) == MAX_RANGES


def test_labelled_as_from_description():
    (pay,) = find_pay("Salary: $95,000 - $120,000")
    assert pay.label == TEXT_LABEL
    assert pay.currency == "USD"


@pytest.mark.parametrize(
    ("text", "guess"),
    [
        ("Salary: $95,000 - $120,000", YEAR),
        ("Pay rate: $22 - $26", HOUR),
    ],
)
def test_unknown_interval_is_a_guess(text, guess):
    (pay,) = find_pay(text)
    assert (pay.interval, pay.interval_guessed) == (guess, True)


def test_unit_in_a_later_phrase_is_not_the_interval():
    (pay,) = find_pay("Annual Compensation: $70,000 with monthly commission.")
    assert (pay.min, pay.interval) == (70000, YEAR)


def test_stated_interval_is_not_a_guess():
    (pay,) = find_pay("Pay: $22 - $26 per hour")
    assert pay.interval_guessed is False


@pytest.mark.parametrize(
    "text",
    [
        "We are a privately owned, $2 billion company.",
        "In 2023 revenue was $14.9 billion and EBITDA was $4.4 billion.",
        "$10,000 Sign on Bonus available for nurses!",
        "Unlimited referral bonuses up to $1,000.",
        "Enjoy a $300 annual wellbeing account.",
        "The project has a budget of $250,000.",
        "Life insurance coverage ($7,500) is included.",
        "We raised $40M in Series B funding.",
        "Estimated weekly stipend: $500",
        "A $1,500 relocation allowance is offered.",
        "Tuition reimbursement up to $5,250 per year.",
        "Our clients manage over $3 trillion in assets.",
        "Includes a $20,000 signing bonus.",
        "Average deals are $10k to $50k per account.",
        "Projects valued at $50,000 - $2,000,000 each.",
        "Earnings include a $5,000 Monthly Personal Performance Bonus.",
        "Paid parental leave. Up to $25,000 Fertility and Family Building Benefit.",
        "We offer a range of certifications worth $10k to every employee.",
        "Pay rate: $1 per hour",
        "No pay listed here, just $ signs and 401(k).",
        "",
    ],
)
def test_ignores_amounts_that_are_not_pay(text):
    assert find_pay(text) == ()


def test_extras_next_to_real_pay_are_ignored():
    text = "Compensation: $33.03-$49.57 per hour + $1 Swing Shift Differential"
    assert ranges(text) == [(33.03, 49.57, HOUR)]


def test_commission_next_to_pay_is_ignored():
    text = "Our reps earn between $40,300 to $49,868 with $20,000 in commissions."
    assert ranges(text) == [(40300, 49868, YEAR)]


def test_on_target_earnings_are_ignored():
    text = "Benefits: $15-20 hourly pay, paid weekly (OTE $68,000)"
    assert ranges(text) == [(15, 20, HOUR)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Pay rate: $139.97 - $139.95", (139.97, 139.97, HOUR)),
        ("Pay: $20.00 / hour - 3 hour shifts, 3 days per week.", (20, 20, HOUR)),
    ],
)
def test_backwards_range_keeps_first_amount(text, expected):
    assert ranges(text) == [expected]


@pytest.mark.parametrize(
    "text",
    [
        "Company paid commuter benefit; $300 per month",
        "Medical insurance for you and your dependents for $106 per month.",
        "Caregiver incentive program – up to $300 per year",
        "Benefits through our plan, only paying around $30/month.",
    ],
)
def test_small_monthly_or_single_yearly_amounts_are_not_hourly_pay(text):
    assert find_pay(text) == ()


def test_benefit_amount_does_not_outrank_the_real_salary():
    text = (
        "Perks: commuter benefit; $300 per month.\n\n"
        "Compensation will be paid in the range of $175,000 - $210,000."
    )
    assert ranges(text) == [(175000, 210000, YEAR)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Base salary between $200,000 - $300,000, monthly production.", (200000, 300000, YEAR)),
        ("Hourly pay rate: $55 Weekly pay at 40 hours: $2,200", (55, 55, HOUR)),
    ],
)
def test_unit_from_the_next_phrase_still_falls_back(text, expected):
    assert ranges(text)[0] == expected


def test_impossible_stated_unit_falls_back_to_a_guess():
    (pay,) = find_pay("The pay range for this position is $19.97 - $27.96 per year.")
    assert (pay.min, pay.max, pay.interval, pay.interval_guessed) == (19.97, 27.96, HOUR, True)


def test_small_amounts_without_pay_words_are_ignored():
    assert find_pay("Join us for $5 coffee Fridays and $20 - $40 parking.") == ()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Senior Tax Accountant: Prominent CPA Firm - $95,000 to $125,000", (95000, 125000)),
        ("Cost Accountant | $75k - $95k + Excellent Benefits", (75000, 95000)),
        ("IT Operations Manager, Nashville Up to $80k", (None, 80000)),
    ],
)
def test_salary_sized_amounts_count_without_pay_words(text, expected):
    (pay,) = find_pay(text)
    assert (pay.min, pay.max, pay.interval) == (*expected, YEAR)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Pay rate: $20.00 per hourBonus eligible: No", (20, 20, HOUR)),
        (
            "Base salary $100,000 - $135,000 dependent on experienceBonus earning potential",
            (100000, 135000, YEAR),
        ),
        ("Competitive base salary - $110k-$140k· Bonus structure", (110000, 140000, YEAR)),
        ("Weekly pay via direct deposit $33.00 per hour· 401K with match", (33, 33, HOUR)),
        ("Base - $125,000 to $150,000Bonus - $150,000 to $175,000", (125000, 150000, YEAR)),
        ("Benefits: 401kSalary Range: $80,000 to $90,000, commensurate", (80000, 90000, YEAR)),
        ("Salary Range: $110k to $120kSanta Barbara, CA", (110000, 120000, YEAR)),
        ("Salary: $74,000 - $88,000*Overtime*Field Role", (74000, 88000, YEAR)),
    ],
)
def test_run_together_lines_do_not_cancel_pay(text, expected):
    assert ranges(text) == [expected]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Job Type: Full Time Pay: 120 – 150k Benefits: Health", (120000, 150000, YEAR)),
        ("Base salary will be in the 110k to 140k range.", (110000, 140000, YEAR)),
        ("Salary: 38.00 - 45.00 Hourly Shift: Day", (38, 45, HOUR)),
        ("The salary range is 173,400.00 to 271,050.00 USD per year.", (173400, 271050, YEAR)),
        ("The base salary range is 264,000 USD - 408,250 USD.", (264000, 408250, YEAR)),
        ("Wage: 28-35/Hour DOE", (28, 35, HOUR)),
        ("Compensation details: 24-29 Hourly Wage", (24, 29, HOUR)),
        ("For New York, the salary range is 70-80k plus bonus.", (70000, 80000, YEAR)),
        ("Pay Range: 62-67/hr depending on experience", (62, 67, HOUR)),
        ("Salary is to a max of 110K base.", (None, 110000, YEAR)),
    ],
)
def test_pay_without_dollar_sign(text, expected):
    assert ranges(text) == [expected]


@pytest.mark.parametrize(
    "text",
    [
        "Must work 40-50 hours per week; pay is great.",
        "Salary depends on 3-5 years of experience.",
        "Pay grade 12, reviewed for 2023-2024.",
        "Salary aside, we have 200-300 employees.",
        "Compensation includes a 10-15% bonus.",
        "Pay is reviewed every 6-12 months.",
        "Salary: competitive. Lift 25-50 lbs.",
        "Pay: 100,000 to 150,000 miles driven a year.",
        "We are 10,000 - 20,000 strong.",
    ],
)
def test_numbers_without_dollar_sign_need_strong_signals(text):
    assert find_pay(text) == ()


def test_huge_input_is_fast():
    text = ("$1 " * 50_000) + ("salary " * 50_000) + "$9" * 50_000
    start = time.perf_counter()
    find_pay(text)
    assert time.perf_counter() - start < 2


def make_posting(description: str, pay: tuple = ()) -> Posting:
    return Posting(
        source="lever",
        source_id="abc",
        company="example",
        title="Analyst",
        url="https://example.com/jobs/abc",
        location="Remote, US",
        remote=True,
        description=description,
        pay=pay,
    )


def test_with_text_pay_fills_missing_pay():
    posting = with_text_pay(make_posting("Salary: $95,000 - $120,000"))
    assert [(p.min, p.max) for p in posting.pay] == [(95000, 120000)]


def test_with_text_pay_keeps_structured_pay():
    structured = (Pay(min=1, max=2, currency="EUR", interval=YEAR),)
    original = make_posting("Salary: $95,000 - $120,000", pay=structured)
    assert with_text_pay(original) is original


def test_with_text_pay_without_pay_in_text_is_unchanged():
    original = make_posting("Great team, great snacks.")
    assert with_text_pay(original) is original
