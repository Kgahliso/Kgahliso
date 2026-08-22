"""The deadline engine.

These are the highest-stakes tests in the codebase. A wrong date here means a
client misses a SARS submission on our advice, and the product is worse than
useless. Every expected value below was derived from the statutory rule and
checked against a calendar.
"""

from datetime import date

import pytest

from app.agents.compliance import holidays
from app.agents.compliance.deadlines import ComplianceProfile, generate

AS_OF = date(2026, 8, 22)


# ── Public holidays ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "year,easter",
    [
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2027, date(2027, 3, 28)),
    ],
)
def test_easter_computus(year, easter):
    assert holidays.easter_sunday(year) == easter


def test_good_friday_and_family_day_derive_from_easter():
    days = holidays.public_holidays(2026)
    assert days[date(2026, 4, 3)] == "Good Friday"
    assert days[date(2026, 4, 6)] == "Family Day"


def test_sunday_holidays_roll_over_to_monday():
    """Public Holidays Act s2(1). Women's Day 2026 falls on a Sunday."""
    days = holidays.public_holidays(2026)
    assert date(2026, 8, 9) in days
    assert days[date(2026, 8, 10)] == "National Women's Day observed"
    assert not holidays.is_business_day(date(2026, 8, 10))


def test_fixed_holidays_are_present():
    days = holidays.public_holidays(2026)
    for day in (date(2026, 1, 1), date(2026, 3, 21), date(2026, 4, 27), date(2026, 12, 16)):
        assert day in days


def test_business_day_helpers():
    assert not holidays.is_business_day(date(2026, 8, 15))  # Saturday
    assert not holidays.is_business_day(date(2026, 6, 16))  # Youth Day
    assert holidays.is_business_day(date(2026, 6, 15))
    assert holidays.previous_business_day(date(2026, 6, 16)) == date(2026, 6, 15)
    assert holidays.next_business_day(date(2026, 6, 16)) == date(2026, 6, 17)


def test_business_day_counting_skips_holidays():
    """15 July 2026 + 30 business days, stepping over the observed Women's Day."""
    assert holidays.add_business_days(date(2026, 7, 15), 30) == date(2026, 8, 27)


def test_last_business_day_of_month_rolls_back_off_a_weekend():
    assert holidays.last_business_day_of_month(2026, 5) == date(2026, 5, 29)  # 31st is a Sunday
    assert holidays.last_business_day_of_month(2026, 12) == date(2026, 12, 31)  # Thursday


def test_add_months_clamps_to_a_short_month():
    assert holidays.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)


# ── Generated obligations ───────────────────────────────────────────────────


def _profile(**overrides) -> ComplianceProfile:
    base = dict(
        financial_year_end_month=2,
        vat_registered=True,
        vat_category="B",
        has_employees=True,
        provisional_taxpayer=True,
        incorporation_date=date(2019, 7, 15),
        include_optional=True,
    )
    base.update(overrides)
    return ComplianceProfile(**base)


def _due(obligations, code, period=None):
    for o in obligations:
        if o.code == code and (period is None or o.period_key == period):
            return o
    raise AssertionError(f"{code} / {period} not generated")


@pytest.fixture(scope="module")
def obligations():
    return generate(_profile(), as_of=AS_OF, horizon_days=200, lookback_days=90)


def test_emp201_is_due_on_the_seventh_of_the_following_month(obligations):
    assert _due(obligations, "EMP201", "2026-07").due_date == date(2026, 8, 7)


def test_emp201_rolls_back_when_the_seventh_is_a_weekend(obligations):
    """7 June 2026 is a Sunday, so the deadline is Friday the 5th."""
    assert _due(obligations, "EMP201", "2026-05").due_date == date(2026, 6, 5)


def test_vat_category_b_periods_end_in_even_months(obligations):
    periods = {o.period_key for o in obligations if o.code == "VAT201"}
    assert {"2026-06", "2026-08", "2026-10"} <= periods
    assert not any(p in periods for p in ("2026-07", "2026-09"))


def test_vat201_is_due_on_the_last_business_day_of_the_following_month(obligations):
    assert _due(obligations, "VAT201", "2026-08").due_date == date(2026, 9, 30)
    # 31 January 2027 is a Sunday.
    assert _due(obligations, "VAT201", "2026-12").due_date == date(2027, 1, 29)


def test_vat_category_a_uses_odd_months():
    obs = generate(_profile(vat_category="A"), as_of=AS_OF, horizon_days=200, lookback_days=90)
    periods = {o.period_key for o in obs if o.code == "VAT201"}
    assert "2026-09" in periods
    assert "2026-08" not in periods


def test_vat_category_c_is_monthly():
    obs = generate(_profile(vat_category="C"), as_of=AS_OF, horizon_days=120, lookback_days=0)
    periods = {o.period_key for o in obs if o.code == "VAT201"}
    assert {"2026-08", "2026-09", "2026-10"} <= periods


def test_first_provisional_payment_falls_at_the_six_month_mark(obligations):
    """February year end, so the year of assessment opens 1 March and the
    sixth month closes 31 August."""
    assert _due(obligations, "IRP6_1", "FY2027").due_date == date(2026, 8, 31)


def test_second_provisional_payment_falls_at_year_end(obligations):
    """28 February 2027 is a Sunday, so it rolls back to Friday the 26th."""
    assert _due(obligations, "IRP6_2", "FY2027").due_date == date(2027, 2, 26)


def test_february_year_end_gets_seven_months_for_the_voluntary_top_up(obligations):
    """The third provisional payment is six months after year end, except for a
    February year end where it is 30 September."""
    assert _due(obligations, "IRP6_3", "FY2026").due_date == date(2026, 9, 30)


def test_non_february_year_end_gets_the_ordinary_six_months():
    obs = generate(
        _profile(financial_year_end_month=6),
        as_of=date(2026, 8, 22),
        horizon_days=200,
        lookback_days=200,
    )
    assert _due(obs, "IRP6_3", "FY2026").due_date == date(2026, 12, 31)


def test_itr14_is_twelve_months_after_year_end(obligations):
    assert _due(obligations, "ITR14", "FY2026").due_date == date(2027, 2, 26)


def test_cipc_annual_return_is_thirty_business_days_after_the_anniversary(obligations):
    assert _due(obligations, "CIPC_AR", "2026").due_date == date(2026, 8, 27)


def test_emp501_generates_both_reconciliations(obligations):
    assert _due(obligations, "EMP501", "2026-annual").due_date == date(2026, 5, 29)
    assert _due(obligations, "EMP501", "2026-interim").due_date == date(2026, 10, 30)


def test_emp501_annual_period_spans_the_full_tax_year(obligations):
    annual = _due(obligations, "EMP501", "2026-annual")
    assert annual.period_start == date(2025, 3, 1)
    assert annual.period_end == date(2026, 2, 28)


# ── Applicability ───────────────────────────────────────────────────────────


def test_a_business_with_no_employees_gets_no_payroll_obligations():
    obs = generate(_profile(has_employees=False), as_of=AS_OF)
    codes = {o.code for o in obs}
    assert not {"EMP201", "EMP501", "COIDA_ROE"} & codes


def test_an_unregistered_business_gets_no_vat_obligations():
    obs = generate(_profile(vat_registered=False), as_of=AS_OF)
    assert "VAT201" not in {o.code for o in obs}


def test_optional_obligations_are_excluded_by_default():
    obs = generate(_profile(include_optional=False), as_of=AS_OF, horizon_days=200)
    assert "IRP6_3" not in {o.code for o in obs}


def test_explicit_exclusions_are_honoured():
    obs = generate(_profile(exclude_codes={"CIPC_AR"}), as_of=AS_OF)
    assert "CIPC_AR" not in {o.code for o in obs}


def test_cipc_is_skipped_when_no_incorporation_date_is_on_file():
    obs = generate(_profile(incorporation_date=None), as_of=AS_OF)
    assert "CIPC_AR" not in {o.code for o in obs}


# ── Status and labelling ────────────────────────────────────────────────────


def test_lookback_surfaces_what_the_client_has_already_missed(obligations):
    overdue = [o for o in obligations if o.status == "overdue"]
    assert overdue, "a client onboarding mid-year must see missed deadlines"
    assert all(o.due_date < AS_OF for o in overdue)


def test_statuses_partition_correctly(obligations):
    for o in obligations:
        if o.due_date < AS_OF:
            assert o.status == "overdue"
        elif (o.due_date - AS_OF).days <= 14:
            assert o.status == "due_soon"
        else:
            assert o.status == "upcoming"


def test_annually_announced_dates_are_flagged_provisional(obligations):
    for code in ("EMP501", "COIDA_ROE", "ITR14"):
        item = next(o for o in obligations if o.code == code)
        assert item.is_provisional_date is True
        assert item.provisional_note and "confirm" in item.provisional_note.lower()


def test_derived_dates_are_not_flagged_provisional(obligations):
    assert _due(obligations, "EMP201", "2026-07").is_provisional_date is False
    assert _due(obligations, "VAT201", "2026-08").is_provisional_date is False


def test_every_obligation_carries_a_checklist_and_a_consequence(obligations):
    for o in obligations:
        assert o.checklist, f"{o.code} has no checklist"
        assert o.penalty_note, f"{o.code} has no penalty note"


def test_results_are_ordered_by_due_date(obligations):
    dates = [o.due_date for o in obligations]
    assert dates == sorted(dates)


def test_generation_is_deterministic():
    a = generate(_profile(), as_of=AS_OF, horizon_days=200)
    b = generate(_profile(), as_of=AS_OF, horizon_days=200)
    assert [(o.code, o.period_key, o.due_date) for o in a] == [
        (o.code, o.period_key, o.due_date) for o in b
    ]


def test_no_duplicate_obligation_instances(obligations):
    keys = [(o.code, o.period_key) for o in obligations]
    assert len(keys) == len(set(keys))
