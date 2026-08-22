"""Collections rules. Which invoice gets chased, and which deliberately does not."""

from datetime import date, timedelta

import pytest

from app.agents.collections.ageing import (
    DunningStage,
    InvoiceView,
    ageing_bucket,
    ageing_summary,
    build_worklist,
    days_sales_outstanding,
    prescription_date,
    prescription_warning,
    priority_score,
    stage_for,
)

TODAY = date(2026, 8, 22)


def _inv(**overrides) -> InvoiceView:
    base = dict(
        invoice_id="00000000-0000-0000-0000-000000000001",
        number="INV-1001",
        customer_name="Acme Trading",
        amount_due_cents=5_000_000,
        due_date=TODAY - timedelta(days=45),
        status="open",
    )
    base.update(overrides)
    return InvoiceView(**base)


@pytest.mark.parametrize(
    "overdue,bucket",
    [
        (-10, "current"),
        (0, "current"),
        (1, "1-30"),
        (30, "1-30"),
        (31, "31-60"),
        (90, "61-90"),
        (91, "90+"),
    ],
)
def test_ageing_buckets_at_their_boundaries(overdue, bucket):
    assert ageing_bucket(TODAY - timedelta(days=overdue), TODAY) == bucket


@pytest.mark.parametrize(
    "overdue,stage",
    [
        (-10, DunningStage.PRE_DUE),
        (0, DunningStage.DUE),
        (7, DunningStage.GENTLE),
        (14, DunningStage.FIRM),
        (30, DunningStage.FINAL),
        (60, DunningStage.HANDOVER),
    ],
)
def test_dunning_ladder_thresholds(overdue, stage):
    assert stage_for(TODAY - timedelta(days=overdue), TODAY) is stage


# ── Prescription ────────────────────────────────────────────────────────────


def test_debt_prescribes_three_years_after_it_fell_due():
    assert prescription_date(date(2023, 8, 22)) == date(2026, 8, 22)


def test_leap_day_due_date_does_not_crash():
    assert prescription_date(date(2024, 2, 29)) == date(2027, 2, 28)


def test_warns_within_the_notice_window():
    # Due 1 Sep 2023 prescribes 1 Sep 2026 — ten days after TODAY.
    warning = prescription_warning(date(2023, 9, 1), TODAY)
    assert warning is not None
    assert "Prescribes on 2026-09-01" in warning
    assert "10 days" in warning


def test_states_plainly_when_a_debt_has_already_prescribed():
    warning = prescription_warning(date(2023, 1, 1), TODAY)
    assert warning and "appears to have prescribed" in warning


def test_no_warning_for_a_recent_debt():
    assert prescription_warning(date(2026, 1, 1), TODAY) is None


# ── Suppression: the part a client audits ───────────────────────────────────


def test_disputed_invoices_are_never_chased():
    _, suppressed = build_worklist([_inv(disputed=True)], TODAY)
    assert len(suppressed) == 1
    assert "disputed" in suppressed[0].reason


def test_a_live_promise_to_pay_suppresses_chasing():
    _, suppressed = build_worklist([_inv(open_promise_date=TODAY + timedelta(days=3))], TODAY)
    assert "promised payment" in suppressed[0].reason


def test_a_lapsed_promise_does_not_suppress():
    chase, _ = build_worklist([_inv(open_promise_date=TODAY - timedelta(days=3))], TODAY)
    assert len(chase) == 1


def test_an_opted_out_contact_is_never_messaged():
    _, suppressed = build_worklist([_inv(contact_opted_out=True)], TODAY)
    assert "opted out" in suppressed[0].reason


def test_minimum_gap_between_contacts_is_enforced():
    _, suppressed = build_worklist([_inv(last_contacted=TODAY - timedelta(days=2))], TODAY)
    assert "minimum gap" in suppressed[0].reason


def test_contact_older_than_the_gap_is_allowed_through():
    chase, _ = build_worklist([_inv(last_contacted=TODAY - timedelta(days=10))], TODAY)
    assert len(chase) == 1


def test_a_stage_already_sent_is_not_repeated():
    _, suppressed = build_worklist(
        [_inv(due_date=TODAY - timedelta(days=20), collection_stage=3)], TODAY
    )
    assert "already sent" in suppressed[0].reason


def test_settled_and_written_off_invoices_are_skipped():
    _, suppressed = build_worklist([_inv(status="paid"), _inv(status="written_off")], TODAY)
    assert len(suppressed) == 2


def test_an_invoice_not_yet_due_is_skipped_until_the_courtesy_window():
    _, suppressed = build_worklist([_inv(due_date=TODAY + timedelta(days=30))], TODAY)
    assert suppressed[0].reason == "not due yet"


def test_the_courtesy_reminder_fires_three_days_before_the_due_date():
    chase, _ = build_worklist([_inv(due_date=TODAY + timedelta(days=3))], TODAY)
    assert chase and chase[0].stage is DunningStage.PRE_DUE


def test_a_zero_balance_is_skipped():
    _, suppressed = build_worklist([_inv(amount_due_cents=0)], TODAY)
    assert "nothing outstanding" in suppressed[0].reason


# ── Prioritisation ──────────────────────────────────────────────────────────


def test_larger_debts_outrank_smaller_ones_at_the_same_age():
    big = priority_score(_inv(amount_due_cents=50_000_000), TODAY)
    small = priority_score(_inv(amount_due_cents=100_000), TODAY)
    assert big > small


def test_recovery_odds_are_respected_so_ancient_debt_does_not_dominate():
    """A two-year-old debt should not outrank a 75-day one of the same size."""
    stale = priority_score(_inv(due_date=TODAY - timedelta(days=800)), TODAY)
    fresh = priority_score(_inv(due_date=TODAY - timedelta(days=75)), TODAY)
    assert fresh > stale


def test_never_contacted_ranks_above_recently_contacted():
    never = priority_score(_inv(), TODAY)
    recent = priority_score(_inv(last_contacted=TODAY - timedelta(days=6)), TODAY)
    assert never > recent


def test_an_invoice_not_yet_due_has_no_priority():
    assert priority_score(_inv(due_date=TODAY + timedelta(days=10)), TODAY) == 0


def test_worklist_is_ordered_by_priority():
    chase, _ = build_worklist(
        [
            _inv(invoice_id="a", number="SMALL", amount_due_cents=200_000),
            _inv(invoice_id="b", number="BIG", amount_due_cents=60_000_000),
        ],
        TODAY,
    )
    assert [c.number for c in chase] == ["BIG", "SMALL"]


def test_final_notice_and_beyond_always_require_a_human():
    chase, _ = build_worklist([_inv(due_date=TODAY - timedelta(days=35))], TODAY)
    assert chase[0].requires_human is True


def test_early_stages_do_not_require_a_human():
    chase, _ = build_worklist([_inv(due_date=TODAY - timedelta(days=8))], TODAY)
    assert chase[0].requires_human is False


# ── Reporting ───────────────────────────────────────────────────────────────


def test_ageing_summary_totals_by_bucket_and_ignores_settled_invoices():
    summary = ageing_summary(
        [
            _inv(due_date=TODAY - timedelta(days=10), amount_due_cents=100_000),
            _inv(due_date=TODAY - timedelta(days=40), amount_due_cents=200_000),
            _inv(due_date=TODAY - timedelta(days=40), amount_due_cents=999_999, status="paid"),
        ],
        TODAY,
    )
    assert summary["1-30"] == 100_000
    assert summary["31-60"] == 200_000
    assert summary["90+"] == 0


def test_dso():
    assert days_sales_outstanding(50_000_000, 200_000_000, 90) == 22.5


def test_dso_with_no_credit_sales_is_zero_not_infinity():
    """Reporting an undefined ratio as a number would read as 'we collect
    instantly', which is the opposite of the truth."""
    assert days_sales_outstanding(5_000_000, 0, 30) == 0.0


def test_every_tone_label_fits_the_column_it_is_stored_in():
    """CollectionAction.tone is String(64); the ladder must not outgrow it."""
    from app.agents.collections.ageing import STAGE_TONE
    from app.models import CollectionAction

    limit = CollectionAction.__table__.c.tone.type.length
    for stage, tone in STAGE_TONE.items():
        assert len(tone) <= limit, f"{stage.name} tone is {len(tone)} chars, column holds {limit}"
