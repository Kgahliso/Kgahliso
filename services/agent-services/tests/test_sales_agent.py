"""Sales agent guardrails, against a real database with a stubbed model.

The point of these tests is not that the model writes well — it is that when
the model misbehaves, nothing bad reaches the client's customer.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.agents.sales.schemas import (
    HandoverReason,
    InboundMessage,
    Intent,
    QualificationSignals,
    SalesReply,
)
from app.agents.sales.service import (
    SalesAgent,
    is_opt_out_keyword,
    normalise_msisdn,
    within_service_window,
)
from app.models import AuditEvent, CatalogueItem, Contact, ConversationState, Lead, Message

# ── Pure helpers ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("0821234567", "+27821234567"),
        ("082 123 4567", "+27821234567"),
        ("+27 82 123 4567", "+27821234567"),
        ("27821234567", "+27821234567"),
        ("0027821234567", "+27821234567"),
    ],
)
def test_msisdn_normalisation_unifies_customer_history(raw, expected):
    """WhatsApp, a web form and a spreadsheet all spell the same number
    differently. If they do not converge, the customer's history fragments."""
    assert normalise_msisdn(raw) == expected


@pytest.mark.parametrize(
    "text", ["STOP", "stop", " Unsubscribe ", "opt out", "remove me", "Los uit", "yekela"]
)
def test_opt_out_keywords_are_recognised_without_a_model_call(text):
    assert is_opt_out_keyword(text)


@pytest.mark.parametrize("text", ["stop by the shop tomorrow", "can you stop the delivery?"])
def test_opt_out_matching_does_not_over_trigger(text):
    assert not is_opt_out_keyword(text)


def test_service_window_tracks_metas_twenty_four_hours():
    now = datetime(2026, 8, 22, 12, 0, tzinfo=UTC)
    assert within_service_window(now - timedelta(hours=23), now)
    assert not within_service_window(now - timedelta(hours=25), now)
    assert not within_service_window(None, now)


# ── Turn handling ───────────────────────────────────────────────────────────


def _reply(**overrides) -> SalesReply:
    base = dict(
        intent=Intent.PRICE_ENQUIRY,
        confidence=0.9,
        detected_language="en",
        reply_text="The 110mm uPVC pipe is R245.00 including VAT, and we have stock.",
        referenced_skus=["PIPE-110"],
        qualification=QualificationSignals(
            has_stated_need=True, has_budget_signal=False, has_timeline=False
        ),
        lead_score=65,
        handover_required=False,
        handover_reason=HandoverReason.NONE,
    )
    base.update(overrides)
    return SalesReply(**base)


@pytest.fixture
def catalogue(db, tenant):
    db.add(
        CatalogueItem(
            tenant_id=tenant.id,
            sku="PIPE-110",
            name="110mm uPVC pipe",
            price_cents=24_500,
            in_stock=True,
        )
    )
    db.flush()


def test_a_grounded_reply_is_delivered_and_creates_a_lead(ctx, llm, catalogue, db):
    llm.queue_response(_reply())
    result = SalesAgent(ctx, llm).handle_inbound(
        InboundMessage(msisdn="0821234567", text="How much is 110mm pipe?", display_name="Thabo")
    )

    assert result.send_allowed is True
    assert result.reply.handover_required is False
    assert "R245.00" in result.reply.reply_text
    assert result.lead_id is not None

    lead = db.execute(select(Lead).where(Lead.id == result.lead_id)).scalar_one()
    assert lead.score == 65


def test_a_reply_citing_an_unknown_sku_is_suppressed_and_escalated(ctx, llm, catalogue, db):
    """The prompt forbids inventing prices. This proves that when the model does
    it anyway, the invented price does not reach the customer."""
    llm.queue_response(
        _reply(
            reply_text="The 200mm pipe is R980.00 and we have 40 in stock.",
            referenced_skus=["PIPE-200"],
        )
    )
    result = SalesAgent(ctx, llm).handle_inbound(
        InboundMessage(msisdn="0821234567", text="How much is 200mm pipe?")
    )

    assert "R980.00" not in result.reply.reply_text
    assert result.reply.handover_required is True
    assert result.reply.unanswered is True
    assert result.reply.referenced_skus == []

    violations = (
        db.execute(select(AuditEvent).where(AuditEvent.action == "reply.grounding_violation"))
        .scalars()
        .all()
    )
    assert violations and violations[-1].detail["unknown_skus"] == ["PIPE-200"]


def test_a_partially_grounded_reply_keeps_only_known_skus(ctx, llm, catalogue):
    llm.queue_response(_reply(referenced_skus=["PIPE-110", "PIPE-999"]))
    result = SalesAgent(ctx, llm).handle_inbound(InboundMessage(msisdn="0821234567", text="pipes?"))
    assert result.reply.referenced_skus == ["PIPE-110"]
    assert result.reply.handover_required is True


def test_opt_out_is_honoured_without_calling_the_model(ctx, llm, db):
    """No response is queued: if the agent tried to call the model, StubLLM
    would raise. Opt-out must survive a model outage."""
    result = SalesAgent(ctx, llm).handle_inbound(InboundMessage(msisdn="0821234567", text="STOP"))

    assert llm.calls == []
    assert result.reply.intent is Intent.OPT_OUT

    contact = db.execute(
        select(Contact).where(Contact.msisdn == "+27821234567", Contact.tenant_id == ctx.id)
    ).scalar_one()
    assert contact.opted_out_at is not None
    assert contact.is_contactable is False


def test_an_opted_out_contact_is_not_messaged_again(ctx, llm, catalogue):
    SalesAgent(ctx, llm).handle_inbound(InboundMessage(msisdn="0821234567", text="stop"))
    llm.queue_response(_reply())
    result = SalesAgent(ctx, llm).handle_inbound(
        InboundMessage(msisdn="0821234567", text="actually how much is pipe?")
    )
    assert result.send_allowed is False
    assert result.send_blocked_reason == "contact has opted out"


def test_a_thread_owned_by_a_human_is_not_answered_by_the_agent(ctx, llm, catalogue, db):
    llm.queue_response(_reply())
    first = SalesAgent(ctx, llm).handle_inbound(InboundMessage(msisdn="0821234567", text="hello"))

    from app.models import Conversation

    conversation = db.get(Conversation, first.conversation_id)
    conversation.state = ConversationState.HUMAN
    db.flush()

    result = SalesAgent(ctx, llm).handle_inbound(
        InboundMessage(msisdn="0821234567", text="are you still there?")
    )
    assert result.send_allowed is False
    assert "human" in result.send_blocked_reason
    assert len(llm.calls) == 1  # the model was not asked a second time


def test_inbound_messages_are_persisted_even_when_the_agent_stays_silent(ctx, llm, db):
    SalesAgent(ctx, llm).handle_inbound(InboundMessage(msisdn="0821234567", text="stop"))
    bodies = (
        db.execute(
            select(Message.body).where(Message.tenant_id == ctx.id).order_by(Message.created_at)
        )
        .scalars()
        .all()
    )
    assert bodies[0] == "stop"


def test_handover_moves_the_conversation_out_of_bot_control(ctx, llm, catalogue, db):
    llm.queue_response(
        _reply(
            intent=Intent.COMPLAINT,
            handover_required=True,
            handover_reason=HandoverReason.COMPLAINT,
            handover_note="Customer says the delivery was damaged.",
            lead_score=10,
        )
    )
    result = SalesAgent(ctx, llm).handle_inbound(
        InboundMessage(msisdn="0821234567", text="the pipes arrived cracked")
    )

    from app.models import Conversation

    conversation = db.get(Conversation, result.conversation_id)
    assert conversation.state is ConversationState.AWAITING_HUMAN
    assert conversation.escalation_reason == "complaint"


def test_a_stale_conversation_requires_a_paid_template(ctx, llm, catalogue, db):
    llm.queue_response(_reply())
    result = SalesAgent(ctx, llm).handle_inbound(
        InboundMessage(
            msisdn="0821234567",
            text="still there?",
            received_at=datetime.now(UTC) - timedelta(hours=30),
        )
    )
    assert result.requires_template is True


def test_the_cached_prompt_prefix_is_byte_identical_across_turns(ctx, llm, catalogue):
    """A drifting prefix is a silent margin leak — it costs the prompt cache on
    every call and nothing surfaces until the invoice."""
    agent = SalesAgent(ctx, llm)
    llm.queue_response(_reply())
    agent.handle_inbound(InboundMessage(msisdn="0821234567", text="first question"))
    llm.queue_response(_reply())
    agent.handle_inbound(InboundMessage(msisdn="0827654321", text="second question"))

    assert llm.calls[0]["agent_instructions"] == llm.calls[1]["agent_instructions"]
    assert llm.calls[0]["tenant_context"] == llm.calls[1]["tenant_context"]
    # ...and the volatile part really does differ, or the assertion above is vacuous.
    assert llm.calls[0]["user_content"] != llm.calls[1]["user_content"]


def test_the_customer_message_is_redacted_before_it_reaches_the_model(ctx, llm, catalogue):
    llm.queue_response(_reply())
    SalesAgent(ctx, llm).handle_inbound(
        InboundMessage(msisdn="0821234567", text="my ID is 8501015800085, please invoice me")
    )
    assert "8501015800085" not in llm.calls[0]["user_content"]
    assert "[SA_ID]" in llm.calls[0]["user_content"]


def test_spam_does_not_create_a_lead(ctx, llm, catalogue):
    llm.queue_response(_reply(intent=Intent.SPAM, lead_score=0, referenced_skus=[]))
    result = SalesAgent(ctx, llm).handle_inbound(
        InboundMessage(msisdn="0821234567", text="CONGRATULATIONS you have won")
    )
    assert result.lead_id is None
