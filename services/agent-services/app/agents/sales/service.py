"""Sales & WhatsApp agent — orchestration.

The LLM decides what to say. This module decides whether we are allowed to say
it, whether it is grounded in the client's catalogue, and what the workflow
should do next.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.agents.sales import prompts
from app.agents.sales.schemas import (
    ConversationSummary,
    HandoverReason,
    InboundMessage,
    Intent,
    SalesReply,
    SalesTurnResponse,
)
from app.deps import TenantContext
from app.llm import LLMClient
from app.models import (
    CatalogueItem,
    ConsentBasis,
    Contact,
    Conversation,
    ConversationState,
    Lead,
    LeadStage,
    Message,
)
from app.redaction import redact_if_enabled

# Meta's customer service window. Outside it, free-form text is rejected by the
# WhatsApp Cloud API and only an approved template may be sent.
SERVICE_WINDOW = timedelta(hours=24)

# Opt-out must never depend on a model call. If the LLM is down, rate limited or
# simply wrong, the customer still gets removed. This list is the safety net;
# the model still classifies the softer phrasings.
OPT_OUT_PATTERNS = re.compile(
    r"^\s*(stop|stop all|unsubscribe|opt\s?out|remove me|delete my (details|number|data)|"
    r"cancel|no more (messages|sms)|los uit|haal my af|yekela|hayi ungathumeli)\s*[.!]?\s*$",
    re.IGNORECASE,
)

# How many recent turns to replay verbatim before leaning on the rolling summary.
VERBATIM_TURNS = 12


def is_opt_out_keyword(text: str) -> bool:
    return bool(OPT_OUT_PATTERNS.match(text or ""))


def within_service_window(last_inbound_at: datetime | None, now: datetime | None = None) -> bool:
    """True when a free-form WhatsApp reply is still permitted."""
    if last_inbound_at is None:
        return False
    now = now or datetime.now(UTC)
    if last_inbound_at.tzinfo is None:
        last_inbound_at = last_inbound_at.replace(tzinfo=UTC)
    return (now - last_inbound_at) < SERVICE_WINDOW


def normalise_msisdn(raw: str) -> str:
    """Normalise a South African number to E.164.

    WhatsApp hands us ``27821234567``; a web form hands us ``082 123 4567``.
    Both must resolve to the same contact or we fragment the customer's history.
    """
    digits = re.sub(r"[^\d+]", "", raw or "")
    if digits.startswith("+"):
        return digits
    if digits.startswith("00"):
        return "+" + digits[2:]
    if digits.startswith("0"):
        return "+27" + digits[1:]
    if digits.startswith("27"):
        return "+" + digits
    return "+" + digits


class SalesAgent:
    def __init__(self, ctx: TenantContext, llm: LLMClient) -> None:
        self.ctx = ctx
        self.db: Session = ctx.db
        self.llm = llm

    # ── persistence helpers ────────────────────────────────────────────────

    def _get_or_create_contact(self, inbound: InboundMessage) -> Contact:
        msisdn = normalise_msisdn(inbound.msisdn)
        contact = self.db.execute(
            select(Contact).where(Contact.tenant_id == self.ctx.id, Contact.msisdn == msisdn)
        ).scalar_one_or_none()

        if contact is None:
            contact = Contact(
                tenant_id=self.ctx.id,
                msisdn=msisdn,
                display_name=inbound.display_name,
                # The customer messaged us first, so the lawful basis for
                # replying is the enquiry itself — not marketing consent.
                consent_basis=ConsentBasis.LEGITIMATE_INTEREST,
                consent_source=f"inbound_{inbound.channel}",
                consent_captured_at=datetime.now(UTC),
            )
            self.db.add(contact)
            self.db.flush()
        elif inbound.display_name and not contact.display_name:
            contact.display_name = inbound.display_name

        return contact

    def _get_or_create_conversation(self, contact: Contact, channel: str) -> Conversation:
        conversation = (
            self.db.execute(
                select(Conversation)
                .where(
                    Conversation.tenant_id == self.ctx.id,
                    Conversation.contact_id == contact.id,
                    Conversation.state != ConversationState.CLOSED,
                )
                .order_by(Conversation.created_at.desc())
            )
            .scalars()
            .first()
        )

        if conversation is None:
            conversation = Conversation(
                tenant_id=self.ctx.id, contact_id=contact.id, channel=channel
            )
            self.db.add(conversation)
            self.db.flush()
        return conversation

    def _catalogue(self) -> list[dict]:
        items = (
            self.db.execute(
                select(CatalogueItem)
                .where(CatalogueItem.tenant_id == self.ctx.id, CatalogueItem.active.is_(True))
                .order_by(CatalogueItem.sku)  # deterministic order keeps the cache warm
            )
            .scalars()
            .all()
        )

        return [
            {
                "sku": i.sku,
                "name": i.name,
                "description": i.description,
                "price": f"R{i.price_cents / 100:,.2f}" if i.price_cents is not None else None,
                "vat": "incl" if i.price_includes_vat else "excl",
                "unit": i.unit,
                "in_stock": i.in_stock,
                "lead_time_days": i.lead_time_days,
            }
            for i in items
        ]

    def _history(self, conversation: Conversation) -> list[Message]:
        return (
            self.db.execute(
                select(Message)
                .where(Message.conversation_id == conversation.id)
                .order_by(Message.created_at.desc())
                .limit(VERBATIM_TURNS)
            )
            .scalars()
            .all()[::-1]
        )

    # ── the turn ───────────────────────────────────────────────────────────

    def handle_inbound(self, inbound: InboundMessage) -> SalesTurnResponse:
        contact = self._get_or_create_contact(inbound)
        conversation = self._get_or_create_conversation(contact, inbound.channel)
        received_at = inbound.received_at or datetime.now(UTC)

        self.db.add(
            Message(
                tenant_id=self.ctx.id,
                conversation_id=conversation.id,
                direction="inbound",
                author="customer",
                body=inbound.text,
                provider_message_id=inbound.provider_message_id,
            )
        )
        conversation.last_inbound_at = received_at
        self.db.flush()

        # 1. Hard opt-out, decided without a model call.
        if is_opt_out_keyword(inbound.text):
            return self._handle_opt_out(contact, conversation)

        # 2. A human has taken the thread over — record and stay quiet.
        if conversation.state == ConversationState.HUMAN:
            self.db.flush()
            audit.record(
                self.db,
                tenant_id=self.ctx.id,
                agent="sales",
                action="inbound.suppressed_human_owned",
                subject_ref=str(conversation.id),
            )
            return SalesTurnResponse(
                conversation_id=conversation.id,
                contact_id=contact.id,
                reply=self._silent_reply(Intent.OTHER),
                send_allowed=False,
                send_blocked_reason="conversation is owned by a human agent",
            )

        # 3. Ask the model.
        reply, usage = self._draft_reply(contact, conversation, inbound)

        # 4. Enforce grounding: a SKU the catalogue does not contain means the
        #    model went off-script, and we do not send that to a customer.
        reply = self._enforce_grounding(reply, conversation)

        if reply.intent == Intent.OPT_OUT:
            return self._handle_opt_out(contact, conversation)

        # 5. Persist the outbound draft and the lead state.
        self.db.add(
            Message(
                tenant_id=self.ctx.id,
                conversation_id=conversation.id,
                direction="outbound",
                author="agent",
                body=reply.reply_text,
                intent=reply.intent.value,
            )
        )

        if reply.handover_required:
            conversation.state = ConversationState.AWAITING_HUMAN
            conversation.escalated_at = datetime.now(UTC)
            conversation.escalation_reason = reply.handover_reason.value

        lead = self._upsert_lead(contact, conversation, reply)
        self.db.flush()

        send_allowed = contact.is_contactable
        blocked_reason = None if send_allowed else "contact has opted out"
        requires_template = not within_service_window(conversation.last_inbound_at)

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="sales",
            action="reply.drafted",
            subject_ref=str(conversation.id),
            detail={
                "intent": reply.intent.value,
                "confidence": reply.confidence,
                "language": reply.detected_language,
                "lead_score": reply.lead_score,
                "handover": reply.handover_required,
                "handover_reason": reply.handover_reason.value,
                "skus": reply.referenced_skus,
            },
            usage=usage,
        )

        return SalesTurnResponse(
            conversation_id=conversation.id,
            contact_id=contact.id,
            reply=reply,
            send_allowed=send_allowed,
            send_blocked_reason=blocked_reason,
            requires_template=requires_template,
            lead_id=lead.id if lead else None,
        )

    # ── internals ──────────────────────────────────────────────────────────

    def _draft_reply(
        self, contact: Contact, conversation: Conversation, inbound: InboundMessage
    ) -> tuple[SalesReply, object]:
        tenant_context = prompts.build_tenant_context(
            business_name=self.ctx.tenant.name,
            profile=self.ctx.tenant.profile or {},
            catalogue=self._catalogue(),
        )

        # History is stored verbatim — it is the client's own record — but it is
        # redacted on the way into the prompt, the same as the live message.
        # Redacting only the current turn leaks every identifier the customer
        # sent earlier in the thread.
        history_lines = [
            f"{'Customer' if m.direction == 'inbound' else 'You'}: {redact_if_enabled(m.body)}"
            for m in self._history(conversation)
        ]

        # Volatile content only, and only here — never in the cached blocks.
        parts = [
            f"Customer name: {contact.display_name or 'unknown'}",
            f"Current time (SAST): {datetime.now(UTC).astimezone().isoformat(timespec='minutes')}",
        ]
        if conversation.summary:
            parts.append(
                "\nEarlier in this conversation:\n" + redact_if_enabled(conversation.summary)
            )
        if history_lines:
            parts.append("\nRecent messages:\n" + "\n".join(history_lines))
        parts.append(f"\nThe customer has just said:\n{redact_if_enabled(inbound.text)}")
        parts.append("\nDraft the reply.")

        result = self.llm.structured(
            agent_instructions=prompts.AGENT_INSTRUCTIONS,
            tenant_context=tenant_context,
            user_content="\n".join(parts),
            output_model=SalesReply,
            max_tokens=2000,
        )
        return result.output, result.usage

    def _enforce_grounding(self, reply: SalesReply, conversation: Conversation) -> SalesReply:
        """Drop unknown SKUs and escalate rather than send an ungrounded claim."""
        if not reply.referenced_skus:
            return reply

        known = set(
            self.db.execute(
                select(CatalogueItem.sku).where(
                    CatalogueItem.tenant_id == self.ctx.id,
                    CatalogueItem.sku.in_(reply.referenced_skus),
                )
            ).scalars()
        )
        unknown = [s for s in reply.referenced_skus if s not in known]
        if not unknown:
            return reply

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="sales",
            action="reply.grounding_violation",
            subject_ref=str(conversation.id),
            outcome="blocked",
            detail={"unknown_skus": unknown},
        )

        return reply.model_copy(
            update={
                "reply_text": (
                    "Let me confirm that for you and come straight back — "
                    "I want to give you the right details."
                ),
                "referenced_skus": [s for s in reply.referenced_skus if s in known],
                "handover_required": True,
                "handover_reason": HandoverReason.LOW_CONFIDENCE,
                "handover_note": (
                    "Agent referenced SKUs not in the catalogue "
                    f"({', '.join(unknown)}); reply was suppressed."
                ),
                "unanswered": True,
            }
        )

    def _handle_opt_out(self, contact: Contact, conversation: Conversation) -> SalesTurnResponse:
        if contact.opted_out_at is None:
            contact.opted_out_at = datetime.now(UTC)
        contact.marketing_opt_in = False
        conversation.state = ConversationState.CLOSED
        self.db.flush()

        confirmation = (
            "Done — you won't get any further messages from us. "
            "If you ever need us, just message this number."
        )
        self.db.add(
            Message(
                tenant_id=self.ctx.id,
                conversation_id=conversation.id,
                direction="outbound",
                author="agent",
                body=confirmation,
                intent=Intent.OPT_OUT.value,
            )
        )
        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="sales",
            action="contact.opted_out",
            subject_ref=str(contact.id),
            detail={"mechanism": "keyword_or_intent"},
        )
        self.db.flush()

        return SalesTurnResponse(
            conversation_id=conversation.id,
            contact_id=contact.id,
            reply=SalesReply(
                intent=Intent.OPT_OUT,
                confidence=1.0,
                detected_language="en",
                reply_text=confirmation,
                qualification=self._empty_qualification(),
                lead_score=0,
                handover_required=False,
            ),
            send_allowed=True,
            requires_template=False,
        )

    def _upsert_lead(
        self, contact: Contact, conversation: Conversation, reply: SalesReply
    ) -> Lead | None:
        if reply.intent in {Intent.SPAM, Intent.OPT_OUT, Intent.SMALL_TALK}:
            return None

        lead = (
            self.db.execute(
                select(Lead).where(
                    Lead.tenant_id == self.ctx.id,
                    Lead.contact_id == contact.id,
                    Lead.stage.notin_([LeadStage.WON, LeadStage.LOST, LeadStage.DISQUALIFIED]),
                )
            )
            .scalars()
            .first()
        )

        if lead is None:
            lead = Lead(
                tenant_id=self.ctx.id,
                contact_id=contact.id,
                conversation_id=conversation.id,
                source=conversation.channel,
            )
            self.db.add(lead)

        lead.score = reply.lead_score
        lead.qualification = reply.qualification.model_dump()
        if reply.referenced_skus:
            lead.product_interest = ", ".join(reply.referenced_skus)

        if reply.intent == Intent.QUOTE_REQUEST:
            lead.stage = LeadStage.QUOTED
        elif reply.lead_score >= 60:
            lead.stage = LeadStage.QUALIFIED
        elif lead.stage == LeadStage.NEW:
            lead.stage = LeadStage.QUALIFYING

        self.db.flush()
        return lead

    def summarise(self, conversation_id: uuid.UUID) -> ConversationSummary:
        conversation = self.db.execute(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.tenant_id == self.ctx.id
            )
        ).scalar_one()

        transcript = "\n".join(
            f"{'Customer' if m.direction == 'inbound' else 'Business'}: {m.body}"
            for m in conversation.messages
        )
        result = self.llm.structured(
            agent_instructions=prompts.SUMMARY_INSTRUCTIONS,
            tenant_context=f"# BUSINESS\nName: {self.ctx.tenant.name}",
            user_content=f"Conversation transcript:\n{redact_if_enabled(transcript)}",
            output_model=ConversationSummary,
            max_tokens=1000,
            effort="low",
        )
        conversation.summary = result.output.summary
        self.db.flush()
        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="sales",
            action="conversation.summarised",
            subject_ref=str(conversation.id),
            usage=result.usage,
        )
        return result.output

    @staticmethod
    def _empty_qualification():
        from app.agents.sales.schemas import QualificationSignals

        return QualificationSignals(
            has_stated_need=False, has_budget_signal=False, has_timeline=False
        )

    def _silent_reply(self, intent: Intent) -> SalesReply:
        return SalesReply(
            intent=intent,
            confidence=1.0,
            detected_language="en",
            reply_text="",
            qualification=self._empty_qualification(),
            lead_score=0,
            handover_required=False,
        )
