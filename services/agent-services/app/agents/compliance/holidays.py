"""South African public holidays.

Needed because almost every SARS deadline is expressed as "the last business
day" or "the 7th, or the last business day before it if that is a weekend or
public holiday". Getting this wrong by one day is the whole product failing at
its one job.

Holidays are computed, not tabulated, so the calendar keeps working in future
years without a maintenance release. Two things are deliberately out of scope
and must be handled by configuration when they occur:

* Once-off holidays proclaimed by the President (election days, days of
  mourning). These are added via ``EXTRA_HOLIDAYS`` at deploy time.
* The Constitutional Court's 2022 finding on the Christian bias of Good Friday
  and Family Day does not change the statutory calendar as it stands.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache

# Once-off proclaimed holidays. Add as they are gazetted.
EXTRA_HOLIDAYS: set[date] = set()


def easter_sunday(year: int) -> date:
    """Anonymous Gregorian computus."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    lunar = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * lunar) // 451
    month, day = divmod(h + lunar - 7 * m + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=32)
def public_holidays(year: int) -> dict[date, str]:
    """Every public holiday in a given calendar year, including Sunday rollovers.

    Public Holidays Act 36 of 1994, s2(1): when a public holiday falls on a
    Sunday, the following Monday is also a public holiday.
    """
    easter = easter_sunday(year)
    holidays: dict[date, str] = {
        date(year, 1, 1): "New Year's Day",
        date(year, 3, 21): "Human Rights Day",
        easter - timedelta(days=2): "Good Friday",
        easter + timedelta(days=1): "Family Day",
        date(year, 4, 27): "Freedom Day",
        date(year, 5, 1): "Workers' Day",
        date(year, 6, 16): "Youth Day",
        date(year, 8, 9): "National Women's Day",
        date(year, 9, 24): "Heritage Day",
        date(year, 12, 16): "Day of Reconciliation",
        date(year, 12, 25): "Christmas Day",
        date(year, 12, 26): "Day of Goodwill",
    }

    for day, name in list(holidays.items()):
        if day.weekday() == 6:  # Sunday
            holidays[day + timedelta(days=1)] = f"{name} observed"

    for extra in EXTRA_HOLIDAYS:
        if extra.year == year:
            holidays.setdefault(extra, "Proclaimed public holiday")

    return holidays


def is_public_holiday(day: date) -> bool:
    return day in public_holidays(day.year)


def is_business_day(day: date) -> bool:
    return day.weekday() < 5 and not is_public_holiday(day)


def previous_business_day(day: date) -> date:
    """The last business day on or before ``day``."""
    while not is_business_day(day):
        day -= timedelta(days=1)
    return day


def next_business_day(day: date) -> date:
    """The first business day on or after ``day``."""
    while not is_business_day(day):
        day += timedelta(days=1)
    return day


def add_business_days(start: date, count: int) -> date:
    """Add ``count`` business days, the way CIPC counts them."""
    day = start
    step = 1 if count >= 0 else -1
    remaining = abs(count)
    while remaining:
        day += timedelta(days=step)
        if is_business_day(day):
            remaining -= 1
    return day


def last_day_of_month(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def last_business_day_of_month(year: int, month: int) -> date:
    return previous_business_day(last_day_of_month(year, month))


def add_months(day: date, months: int) -> date:
    """Shift by calendar months, clamping to the end of a short month."""
    total = day.month - 1 + months
    year = day.year + total // 12
    month = total % 12 + 1
    return date(year, month, min(day.day, last_day_of_month(year, month).day))
