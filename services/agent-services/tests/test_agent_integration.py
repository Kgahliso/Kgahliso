"""Cross-agent integration: entitlement, tenant isolation, and the guardrails
that override the model."""

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.agents.collections.schemas import (
    DunningMessage,
    InvoiceIn,
    PaymentPromise,
    ReconciliationMatch,
    ReconciliationOut,
)
from app.agents.collections.service import CollectionsAgent
from app.agents.compliance.service import ComplianceAgent
from app.agents.insights.schemas import BriefNarrative
from app.agents.insights.service import InsightsAgent
from app.agents.tender.schemas import BidRecommendation, TenderIn
from app.agents.tender.service import TenderAgent
from app.deps import TenantContext, require_agent
from app.models import (
    AgentSlug,
    AgentSubscription,
    BidDecision,
    Invoice,
    InvoiceStatus,
    ObligationStatus,
    PromiseToPay,
    SubscriptionStatus,
    Tenant,
)

TODAY = date(2026, 8, 22)


# ── Entitlement ─────────────────────────────────────────────────────────────


def test_an_unsubscribed_tenant_cannot_reach_an_agent(db, tenant):
    db.execute(
        select(AgentSubscription).where(AgentSubscription.tenant_id == tenant.id)
    )  # warm the identity map
    sub = db.execute(
        select(AgentSubscription).where(
            AgentSubscription.tenant_id == tenant.id, AgentSubscription.agent == AgentSlug.TENDER
        )
    ).scalar_one()
    db.delete(sub)
    db.flush()

    check = require_agent(AgentSlug.TENDER)
    with pytest.raises(HTTPException) as exc:
        check(TenantContext(tenant=tenant, db=db))
    assert exc.value.status_code == 403


def test_a_suspended_subscription_is_blocked_with_payment_required(db, tenant):
    sub = db.execute(
        select(AgentSubscription).where(
            AgentSubscription.tenant_id == tenant.id, AgentSubscription.agent == AgentSlug.SALES
        )
    ).scalar_one()
    sub.status = SubscriptionStatus.SUSPENDED
    db.flush()

    with pytest.raises(HTTPException) as exc:
        require_agent(AgentSlug.SALES)(TenantContext(tenant=tenant, db=db))
    assert exc.value.status_code == 402


# ── Tenant isolation ────────────────────────────────────────────────────────


def test_one_tenants_invoices_are_invisible_to_another(db, tenant, llm):
    other = Tenant(slug="other-co", name="Other Co")
    db.add(other)
    db.flush()

    invoice = InvoiceIn(
        external_id="X-1",
        number="INV-9001",
        customer_name="Shared Customer",
        issue_date=TODAY - timedelta(days=60),
        due_date=TODAY - timedelta(days=30),
        total_cents=10_000_00,
        amount_due_cents=10_000_00,
    )
    CollectionsAgent(TenantContext(tenant=tenant, db=db), llm).sync_invoices("csv", [invoice])

    other_worklist = CollectionsAgent(TenantContext(tenant=other, db=db), llm).worklist(TODAY)
    assert other_worklist.chase == []
    assert other_worklist.total_outstanding_cents == 0

    own_worklist = CollectionsAgent(TenantContext(tenant=tenant, db=db), llm).worklist(TODAY)
    assert [c.number for c in own_worklist.chase] == ["INV-9001"]


# ── Collections ─────────────────────────────────────────────────────────────


def _invoice(**overrides) -> InvoiceIn:
    base = dict(
        external_id="INV-EXT-1",
        number="INV-1042",
        customer_name="Mahlangu Trading",
        issue_date=TODAY - timedelta(days=75),
        due_date=TODAY - timedelta(days=45),
        total_cents=8_400_000,
        amount_due_cents=8_400_000,
        customer_msisdn="0821112222",
    )
    base.update(overrides)
    return InvoiceIn(**base)


def test_sync_creates_invoices_and_links_a_contact(ctx, llm, db):
    result = CollectionsAgent(ctx, llm).sync_invoices("xero", [_invoice()])
    assert result.created == 1

    row = db.execute(select(Invoice).where(Invoice.tenant_id == ctx.id)).scalar_one()
    assert row.contact_id is not None
    assert row.status is InvoiceStatus.OPEN


def test_sync_is_idempotent(ctx, llm):
    agent = CollectionsAgent(ctx, llm)
    agent.sync_invoices("xero", [_invoice()])
    second = agent.sync_invoices("xero", [_invoice()])
    assert (second.created, second.updated) == (0, 1)


def test_a_settled_invoice_leaves_the_worklist(ctx, llm):
    agent = CollectionsAgent(ctx, llm)
    agent.sync_invoices("xero", [_invoice()])
    agent.sync_invoices("xero", [_invoice(amount_due_cents=0)])
    assert agent.worklist(TODAY).chase == []


def test_a_disputed_invoice_is_suppressed_with_the_reason_shown(ctx, llm):
    agent = CollectionsAgent(ctx, llm)
    agent.sync_invoices("xero", [_invoice(dispute_reason="work not completed")])
    worklist = agent.worklist(TODAY)
    assert worklist.chase == []
    assert "disputed" in worklist.suppressed[0].reason


def test_drafting_for_a_disputed_invoice_is_refused(ctx, llm, db):
    agent = CollectionsAgent(ctx, llm)
    agent.sync_invoices("xero", [_invoice(dispute_reason="already paid")])
    invoice = db.execute(select(Invoice).where(Invoice.tenant_id == ctx.id)).scalar_one()
    with pytest.raises(ValueError, match="disputed"):
        agent.draft_message(invoice.id)


def test_the_ladder_forces_human_approval_even_if_the_model_says_otherwise(ctx, llm, db):
    """45 days overdue is the final-notice stage, which carries legal weight."""
    agent = CollectionsAgent(ctx, llm)
    agent.sync_invoices("xero", [_invoice()])
    invoice = db.execute(select(Invoice).where(Invoice.tenant_id == ctx.id)).scalar_one()

    llm.queue_response(
        DunningMessage(
            channel="whatsapp",
            body="Invoice INV-1042 for R84 000.00 is 45 days overdue. When can we expect payment?",
            tone_used="formal, final notice before escalation",
            includes_payment_details=True,
            requires_human_approval=False,  # the model says it is fine to send
        )
    )
    message = agent.draft_message(invoice.id, as_of=TODAY)
    assert message.requires_human_approval is True
    assert "legal weight" in message.approval_reason


def test_a_dispute_in_a_customer_reply_halts_chasing_immediately(ctx, llm, db):
    agent = CollectionsAgent(ctx, llm)
    agent.sync_invoices("xero", [_invoice()])
    invoice = db.execute(select(Invoice).where(Invoice.tenant_id == ctx.id)).scalar_one()

    llm.queue_response(
        PaymentPromise(
            promise_detected=False,
            is_dispute=True,
            dispute_summary="Customer says half the delivery was short",
            sentiment="confused",
            suggested_action="Check the delivery note before chasing again",
            confidence=0.9,
        )
    )
    agent.interpret_reply(invoice.id, "You never delivered half of it")

    db.refresh(invoice)
    assert invoice.status is InvoiceStatus.DISPUTED
    assert agent.worklist(TODAY).chase == []


def test_a_promise_to_pay_is_recorded_and_suppresses_chasing(ctx, llm, db):
    agent = CollectionsAgent(ctx, llm)
    agent.sync_invoices("xero", [_invoice()])
    invoice = db.execute(select(Invoice).where(Invoice.tenant_id == ctx.id)).scalar_one()

    llm.queue_response(
        PaymentPromise(
            promise_detected=True,
            promised_date=TODAY + timedelta(days=5),
            promised_amount_cents=8_400_000,
            sentiment="cooperative",
            suggested_action="Follow up on the promised date",
            confidence=0.9,
        )
    )
    agent.interpret_reply(invoice.id, "I'll pay next Friday")

    promise = db.execute(select(PromiseToPay).where(PromiseToPay.tenant_id == ctx.id)).scalar_one()
    assert promise.promised_date == TODAY + timedelta(days=5)

    worklist = agent.worklist(TODAY)
    assert worklist.chase == []
    assert "promised payment" in worklist.suppressed[0].reason


def test_a_broken_promise_is_marked_and_the_invoice_returns_to_the_worklist(ctx, llm, db):
    agent = CollectionsAgent(ctx, llm)
    agent.sync_invoices("xero", [_invoice()])
    invoice = db.execute(select(Invoice).where(Invoice.tenant_id == ctx.id)).scalar_one()
    db.add(
        PromiseToPay(
            tenant_id=ctx.id,
            invoice_id=invoice.id,
            promised_date=TODAY - timedelta(days=2),
            promised_amount_cents=8_400_000,
        )
    )
    db.flush()

    assert agent.review_promises(TODAY) == {"kept": 0, "broken": 1}
    assert len(agent.worklist(TODAY).chase) == 1


def test_reconciliation_forces_review_on_anything_but_an_exact_match(ctx, llm):
    """A wrongly cleared invoice stops the client chasing money they are owed."""
    llm.queue_response(
        ReconciliationOut(
            matches=[
                ReconciliationMatch(
                    bank_reference="MAHLANGU",
                    amount_cents=8_300_000,
                    matched_invoice_numbers=["INV-1042"],
                    match_type="partial",
                    confidence=0.95,
                    reasoning="Short by R1 000, consistent with bank charges",
                    requires_review=False,  # the model was confident
                )
            ],
            unmatched_count=0,
            review_count=0,
        )
    )
    out = CollectionsAgent(ctx, llm).reconcile(
        [{"date": "2026-08-20", "reference": "MAHLANGU", "amount_cents": 8_300_000}]
    )
    assert out.matches[0].requires_review is True
    assert out.review_count == 1


# ── Tender ──────────────────────────────────────────────────────────────────


def _tender(**overrides) -> TenderIn:
    from datetime import UTC, datetime

    base = dict(
        source="etenders",
        reference="WCG-2026-114",
        title="Construction of municipal water reticulation, Ward 12",
        buyer="City of Tshwane",
        province="Gauteng",
        category="civil construction water reticulation",
        closing_at=datetime(2026, 9, 20, 11, 0, tzinfo=UTC),
        estimated_value_cents=450_000_000,
        required_cidb_grading="5CE",
    )
    base.update(overrides)
    return TenderIn(**base)


def _recommendation(decision=BidDecision.BID) -> BidRecommendation:
    return BidRecommendation(
        decision=decision,
        headline="Worth bidding — this is your core work in your home province.",
        rationale="Scope matches your reticulation experience and your grading clears it.",
        win_themes=["Four comparable awards in Gauteng"],
        key_risks=["Priced against larger contractors"],
        effort_estimate_hours=24,
    )


def test_ingest_is_idempotent(ctx, llm, db):
    agent = TenderAgent(ctx, llm)
    first = agent.ingest(_tender())
    second = agent.ingest(_tender())
    assert first.id == second.id


def test_a_good_tender_is_assessed_as_worth_bidding(ctx, llm, db):
    tenant = ctx.tenant
    tenant.profile = {
        **tenant.profile,
        "categories": ["civil construction", "water reticulation"],
        "provinces": ["Gauteng"],
        "tax_compliant": True,
        "max_contract_value_cents": 800_000_000,
        "past_projects": [{"category": "water reticulation", "title": "Ward 8 pipeline"}],
    }
    db.flush()

    agent = TenderAgent(ctx, llm)
    llm.queue_response(_recommendation())
    result = agent.assess(agent.ingest(_tender()))

    assert result.decision is BidDecision.BID
    assert result.fit_score >= 70
    assert not result.disqualifiers
    assert "CSD" in [d["code"] for d in result.required_documents]


def test_a_disqualifier_overrides_the_models_recommendation(ctx, llm, db):
    """The model may argue for bidding. A missed compulsory briefing is final."""
    from datetime import UTC, datetime

    tenant = ctx.tenant
    tenant.profile = {**tenant.profile, "tax_compliant": True, "provinces": ["Gauteng"]}
    db.flush()

    agent = TenderAgent(ctx, llm)
    llm.queue_response(_recommendation(decision=BidDecision.BID))
    result = agent.assess(
        agent.ingest(
            _tender(
                reference="WCG-2026-115",
                briefing_compulsory=True,
                briefing_at=datetime(2026, 8, 1, 10, 0, tzinfo=UTC),
            )
        )
    )

    assert result.decision is BidDecision.NO_BID
    assert result.recommendation.decision is BidDecision.NO_BID
    assert any("briefing" in d for d in result.disqualifiers)


def test_pricing_scenarios_need_no_model_call(ctx, llm):
    out = TenderAgent(ctx, llm).price_scenario(
        __import__("app.agents.tender.schemas", fromlist=["PricingScenarioIn"]).PricingScenarioIn(
            our_price_cents=1_100_000, assumed_lowest_price_cents=1_000_000
        )
    )
    assert out["price_points"] == 72.0
    assert out["goal_points_are_estimated"] is True  # from the tenant's B-BBEE level
    assert llm.calls == []


# ── Compliance ──────────────────────────────────────────────────────────────


def test_the_calendar_persists_instances_and_hides_filed_periods(ctx, llm, db):
    from app.agents.compliance.schemas import SubmissionIn
    from app.models import ObligationInstance

    agent = ComplianceAgent(ctx, llm)
    calendar = agent.calendar(as_of=TODAY, horizon_days=120, lookback_days=60)
    codes = {o.code for o in calendar.overdue + calendar.due_soon + calendar.upcoming}
    assert "EMP201" in codes

    target = next(o for o in calendar.upcoming if o.code == "EMP201")
    agent.mark_submitted(
        SubmissionIn(obligation_code="EMP201", period_key=target.period_key, reference="EFILE-123")
    )

    refreshed = agent.calendar(as_of=TODAY, horizon_days=120, lookback_days=60)
    assert not any(
        o.code == "EMP201" and o.period_key == target.period_key
        for o in refreshed.overdue + refreshed.due_soon + refreshed.upcoming
    )

    row = db.execute(
        select(ObligationInstance).where(
            ObligationInstance.tenant_id == ctx.id,
            ObligationInstance.period_key == target.period_key,
            ObligationInstance.obligation_code == "EMP201",
        )
    ).scalar_one()
    assert row.status is ObligationStatus.SUBMITTED


def test_the_calendar_always_carries_the_not_tax_advice_disclaimer(ctx, llm):
    calendar = ComplianceAgent(ctx, llm).calendar(as_of=TODAY)
    assert "not tax advice" in calendar.disclaimer


def test_reminders_fire_on_the_scheduled_offsets_only(ctx, llm, db):
    from app.models import ObligationInstance

    agent = ComplianceAgent(ctx, llm)
    agent.calendar(as_of=TODAY, horizon_days=200, lookback_days=0)

    row = (
        db.execute(
            select(ObligationInstance).where(
                ObligationInstance.tenant_id == ctx.id,
                ObligationInstance.obligation_code == "EMP201",
            )
        )
        .scalars()
        .first()
    )

    on_offset = agent.due_for_reminder(row.due_date - timedelta(days=7))
    off_offset = agent.due_for_reminder(row.due_date - timedelta(days=6))
    assert any(r["code"] == "EMP201" for r in on_offset)
    assert not any(r["code"] == "EMP201" and r.get("period") == row.period_key for r in off_offset)


# ── Insights ────────────────────────────────────────────────────────────────


def test_the_brief_only_reports_on_agents_the_tenant_pays_for(ctx, llm, db):
    for agent_slug in (AgentSlug.TENDER, AgentSlug.COLLECTIONS):
        sub = db.execute(
            select(AgentSubscription).where(
                AgentSubscription.tenant_id == ctx.id, AgentSubscription.agent == agent_slug
            )
        ).scalar_one()
        sub.status = SubscriptionStatus.CANCELLED
    db.flush()

    llm.queue_response(
        BriefNarrative(
            headline="A quiet week.",
            narrative="Nothing material moved.",
            actions=["Review the debtors book on Friday"],
        )
    )
    brief = InsightsAgent(ctx, llm).brief(as_of=TODAY, persist=False)

    keys = {m.key for m in brief.metrics}
    assert "receivables" not in keys  # collections is cancelled
    assert "tenders_assessed" not in keys  # tender is cancelled
    assert "Finance & Collections" in brief.coverage_note
    assert "Not covered" in brief.coverage_note


def test_overdue_statutory_filings_raise_a_critical_alert(ctx, llm, db):
    ComplianceAgent(ctx, llm).calendar(as_of=TODAY, horizon_days=30, lookback_days=120)

    llm.queue_response(
        BriefNarrative(headline="Filings are behind.", narrative="Catch up.", actions=["File it"])
    )
    brief = InsightsAgent(ctx, llm).brief(as_of=TODAY, persist=False)

    critical = [a for a in brief.alerts if a.severity == "critical"]
    assert any("overdue" in a.title for a in critical)
    assert any("Tax Compliance Status" in a.detail for a in critical)


def test_debtor_concentration_is_flagged(ctx, llm, db):
    CollectionsAgent(ctx, llm).sync_invoices(
        "csv",
        [
            _invoice(
                external_id="A",
                number="INV-A",
                customer_name="Big Customer",
                amount_due_cents=90_000_00,
                total_cents=90_000_00,
            ),
            _invoice(
                external_id="B",
                number="INV-B",
                customer_name="Small Customer",
                amount_due_cents=10_000_00,
                total_cents=10_000_00,
            ),
        ],
    )
    llm.queue_response(
        BriefNarrative(
            headline="Concentration risk.",
            narrative="One customer dominates.",
            actions=["Call Big Customer"],
        )
    )
    brief = InsightsAgent(ctx, llm).brief(as_of=TODAY, persist=False)
    assert any("concentration" in a.title.lower() for a in brief.alerts)
