"""Deadline engine.

Turns the rules in ``app/data/sars_obligations.yaml`` plus one tenant's
circumstances into a dated list of what they owe and when. Pure arithmetic —
no model is involved in producing a date, because a hallucinated deadline is
the single worst thing this product could do.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.agents.compliance import holidays

RULES_PATH = Path(__file__).resolve().parents[2] / "data" / "sars_obligations.yaml"


@lru_cache(maxsize=1)
def load_rules() -> dict[str, Any]:
    with RULES_PATH.open() as fh:
        return yaml.safe_load(fh)


@dataclass
class ComplianceProfile:
    """The tenant facts that decide which obligations apply."""

    financial_year_end_month: int = 2
    vat_registered: bool = False
    vat_category: str = "B"
    has_employees: bool = False
    provisional_taxpayer: bool = True
    incorporation_date: date | None = None
    exclude_codes: set[str] = field(default_factory=set)
    include_optional: bool = False


@dataclass
class Obligation:
    code: str
    name: str
    authority: str
    period_key: str
    period_start: date | None
    period_end: date | None
    due_date: date
    days_until_due: int
    status: str
    is_provisional_date: bool
    provisional_note: str | None
    checklist: list[str]
    penalty_note: str | None
    variant: str | None = None


# ─────────────────────────────────────────────────────────────────────────────
# Applicability
# ─────────────────────────────────────────────────────────────────────────────


def applies(rule: dict, profile: ComplianceProfile) -> bool:
    if rule["code"] in profile.exclude_codes:
        return False
    if rule.get("optional") and not profile.include_optional:
        return False

    condition = rule.get("applies_when", "always")
    return {
        "always": True,
        "vat_registered": profile.vat_registered,
        "has_employees": profile.has_employees,
        "provisional_taxpayer": profile.provisional_taxpayer,
    }.get(condition, True)


# ─────────────────────────────────────────────────────────────────────────────
# Date arithmetic
# ─────────────────────────────────────────────────────────────────────────────


def _resolve_day(year: int, month: int, day_spec: int | str) -> date:
    if day_spec == "last_day":
        return holidays.last_day_of_month(year, month)
    if day_spec == "last_business_day":
        return holidays.last_business_day_of_month(year, month)
    last = holidays.last_day_of_month(year, month).day
    return date(year, month, min(int(day_spec), last))


def _adjust(day: date, mode: str) -> date:
    if mode == "previous_business_day":
        return holidays.previous_business_day(day)
    if mode == "next_business_day":
        return holidays.next_business_day(day)
    return day


def financial_year_end(fy_end_month: int, year_of_assessment_end: int) -> date:
    """Last day of the financial year ending in ``year_of_assessment_end``."""
    return holidays.last_day_of_month(year_of_assessment_end, fy_end_month)


def financial_year_start(fy_end_month: int, year_of_assessment_end: int) -> date:
    end = financial_year_end(fy_end_month, year_of_assessment_end)
    start = holidays.add_months(end, -11)
    return date(start.year, start.month, 1)


def due_date_for(
    rule: dict,
    *,
    period_end: date | None = None,
    profile: ComplianceProfile,
    reference_year: int,
    variant: dict | None = None,
) -> date:
    """Apply one obligation's ``due_rule`` to produce a concrete date."""
    spec = rule["due_rule"]
    anchor = spec["anchor"]

    if anchor == "period_end":
        assert period_end is not None
        base = holidays.add_months(period_end, spec.get("offset_months", 0))
        day = _resolve_day(base.year, base.month, spec.get("day", "last_day"))

    elif anchor == "variant_due":
        assert variant is not None
        # The reconciliation's due month sits in the calendar year in which the
        # period ends, except for the annual run whose period crosses February.
        year = reference_year
        day = _resolve_day(year, variant["due_month"], variant.get("due_day", "last_day"))

    elif anchor == "financial_year_start":
        start = financial_year_start(profile.financial_year_end_month, reference_year)
        base = holidays.add_months(start, spec.get("offset_months", 0) - 1)
        day = _resolve_day(base.year, base.month, spec.get("day", "last_day"))

    elif anchor == "financial_year_end":
        fy_end = financial_year_end(profile.financial_year_end_month, reference_year)
        offset = spec.get("offset_months", 0)
        # A February year end gets an extra month on the voluntary third
        # provisional payment, so the deadline lands on 30 September.
        if profile.financial_year_end_month == 2 and "february_year_end_offset_months" in spec:
            offset = spec["february_year_end_offset_months"]
        base = holidays.add_months(fy_end, offset)
        day = _resolve_day(base.year, base.month, spec.get("day", "last_day"))

    elif anchor == "incorporation_anniversary":
        assert profile.incorporation_date is not None
        anniversary = _safe_anniversary(profile.incorporation_date, reference_year)
        day = holidays.add_business_days(anniversary, spec.get("business_days_after", 0))

    elif anchor == "fixed_date":
        day = _resolve_day(reference_year, spec["month"], spec.get("day", "last_day"))

    else:  # pragma: no cover — guarded by the ruleset review
        raise ValueError(f"unknown due_rule anchor {anchor!r}")

    return _adjust(day, spec.get("adjust", "none"))


def _safe_anniversary(original: date, year: int) -> date:
    try:
        return original.replace(year=year)
    except ValueError:  # 29 February incorporation
        return date(year, 2, 28)


# ─────────────────────────────────────────────────────────────────────────────
# Generation
# ─────────────────────────────────────────────────────────────────────────────


def _status(due: date, as_of: date, threshold_days: int) -> str:
    delta = (due - as_of).days
    if delta < 0:
        return "overdue"
    if delta <= threshold_days:
        return "due_soon"
    return "upcoming"


def _vat_period_ends(profile: ComplianceProfile, start: date, end: date) -> list[date]:
    rule = next(r for r in load_rules()["obligations"] if r["code"] == "VAT201")
    variant = next(
        (v for v in rule["variants"] if v["key"] == profile.vat_category), rule["variants"][1]
    )
    months = set(variant["period_end_months"])

    out: list[date] = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        if cursor.month in months:
            out.append(holidays.last_day_of_month(cursor.year, cursor.month))
        cursor = holidays.add_months(cursor, 1)
    return out


def _monthly_period_ends(start: date, end: date) -> list[date]:
    out: list[date] = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        out.append(holidays.last_day_of_month(cursor.year, cursor.month))
        cursor = holidays.add_months(cursor, 1)
    return out


def generate(
    profile: ComplianceProfile,
    *,
    as_of: date | None = None,
    horizon_days: int = 180,
    lookback_days: int = 90,
) -> list[Obligation]:
    """Every obligation instance falling in the window around ``as_of``.

    Lookback matters as much as horizon: a client who signed up in June needs to
    see the VAT return they already missed, not just the next one.
    """
    as_of = as_of or date.today()
    rules = load_rules()
    threshold = rules["status_thresholds"]["due_soon_days"]
    window_start = as_of - _days(lookback_days)
    window_end = as_of + _days(horizon_days)

    out: list[Obligation] = []

    for rule in rules["obligations"]:
        if not applies(rule, profile):
            continue

        announced = bool(rule.get("announced"))
        note = rule["due_rule"].get("note")
        provisional_note = None
        if announced:
            provisional_note = (
                f"{rule['authority']} publishes this deadline each year and it has moved "
                "in the past. Treat this date as provisional and confirm it against the "
                "current official notice."
            )
        elif note:
            provisional_note = note

        for instance in _instances(rule, profile, window_start, window_end, as_of):
            due, period_start, period_end, period_key, variant_key = instance
            if not (window_start <= due <= window_end):
                continue
            out.append(
                Obligation(
                    code=rule["code"],
                    name=rule["name"],
                    authority=rule["authority"],
                    period_key=period_key,
                    period_start=period_start,
                    period_end=period_end,
                    due_date=due,
                    days_until_due=(due - as_of).days,
                    status=_status(due, as_of, threshold),
                    is_provisional_date=announced,
                    provisional_note=provisional_note,
                    checklist=list(rule.get("checklist", [])),
                    penalty_note=rule.get("penalty_note"),
                    variant=variant_key,
                )
            )

    out.sort(key=lambda o: (o.due_date, o.code))
    return out


def _days(n: int):
    from datetime import timedelta

    return timedelta(days=n)


def _instances(
    rule: dict, profile: ComplianceProfile, window_start: date, window_end: date, as_of: date
) -> list[tuple[date, date | None, date | None, str, str | None]]:
    """Enumerate (due, period_start, period_end, period_key, variant) tuples."""
    code = rule["code"]
    frequency = rule["frequency"]
    results: list[tuple[date, date | None, date | None, str, str | None]] = []

    # Period-driven obligations: walk the periods, derive each due date.
    if frequency in {"monthly", "bi_monthly"}:
        # Reach back far enough that a period ending before the window can still
        # have a due date inside it.
        scan_start = holidays.add_months(window_start, -3)
        scan_end = holidays.add_months(window_end, 1)
        period_ends = (
            _vat_period_ends(profile, scan_start, scan_end)
            if code == "VAT201"
            else _monthly_period_ends(scan_start, scan_end)
        )
        for period_end in period_ends:
            due = due_date_for(
                rule, period_end=period_end, profile=profile, reference_year=period_end.year
            )
            if code == "VAT201":
                span = 1 if profile.vat_category == "C" else 2
                period_start = date(
                    *_month_shift(period_end.year, period_end.month, -(span - 1)), 1
                )
                key = f"{period_end:%Y-%m}"
                variant = profile.vat_category
            else:
                period_start = date(period_end.year, period_end.month, 1)
                key = f"{period_end:%Y-%m}"
                variant = None
            results.append((due, period_start, period_end, key, variant))
        return results

    if frequency == "biannual":
        for year in _years_in(window_start, window_end):
            for variant in rule["variants"]:
                due = _adjust(
                    _resolve_day(year, variant["due_month"], variant.get("due_day", "last_day")),
                    rule["due_rule"].get("adjust", "none"),
                )
                start_year = year - 1 if variant["key"] == "annual" else year
                period_start = date(start_year, variant["period_start_month"], 1)
                period_end = holidays.last_day_of_month(
                    year if variant["key"] != "annual" else year, variant["period_end_month"]
                )
                results.append(
                    (due, period_start, period_end, f"{year}-{variant['key']}", variant["key"])
                )
        return results

    # Annual obligations, anchored on the tenant's own year end or anniversary.
    for year in _years_in(window_start, window_end):
        anchor = rule["due_rule"]["anchor"]
        if anchor == "incorporation_anniversary" and profile.incorporation_date is None:
            continue
        due = due_date_for(rule, profile=profile, reference_year=year)
        if anchor in {"financial_year_start", "financial_year_end"}:
            period_start = financial_year_start(profile.financial_year_end_month, year)
            period_end = financial_year_end(profile.financial_year_end_month, year)
            key = f"FY{year}"
        else:
            period_start = period_end = None
            key = str(year)
        results.append((due, period_start, period_end, key, None))
    return results


def _years_in(start: date, end: date) -> list[int]:
    # One year either side, so a deadline computed off an adjacent year of
    # assessment still lands in the window.
    return list(range(start.year - 1, end.year + 2))


def _month_shift(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, total % 12 + 1
