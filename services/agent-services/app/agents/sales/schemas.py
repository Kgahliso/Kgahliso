"""Structured contracts for the Sales & WhatsApp agent.

These models are the API between the LLM and the workflow. n8n branches on
``handover_required`` and ``intent``; it never parses prose.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class Intent(str, enum.Enum):
    PRICE_ENQUIRY = "price_enquiry"
    PRODUCT_QUESTION = "product_question"
    AVAILABILITY = "availability"
    QUOTE_REQUEST = "quote_request"
    ORDER_STATUS = "order_status"
    BOOKING = "booking"
    COMPLAINT = "complaint"
    SUPPORT = "support"
    PAYMENT = "payment"
    OPT_OUT = "opt_out"
    SPAM = "spam"
    SMALL_TALK = "small_talk"
    OTHER = "other"


class HandoverReason(str, enum.Enum):
    NONE = "none"
    COMPLAINT = "complaint"
    PRICE_NEGOTIATION = "price_negotiation"
    OUT_OF_SCOPE = "out_of_scope"
    CUSTOMER_REQUESTED = "customer_requested"
    LOW_CONFIDENCE = "low_confidence"
    HIGH_VALUE = "high_value"
    REPEATED_FAILURE = "repeated_failure"
    LEGAL_OR_REGULATORY = "legal_or_regulatory"


class QualificationSignals(BaseModel):
    """BANT-ish, trimmed to what an SME actually needs to triage a WhatsApp lead."""

    has_stated_need: bool = Field(description="Customer named a specific product or problem")
    has_budget_signal: bool = Field(description="Mentioned budget, quantity or price band")
    has_timeline: bool = Field(description="Mentioned when they need it")
    is_decision_maker: bool | None = Field(
        default=None, description="Null when not yet established"
    )
    quantity: str | None = None
    timeline: str | None = None
    budget_hint: str | None = None


class SalesReply(BaseModel):
    """One turn of the sales agent."""

    intent: Intent
    confidence: float = Field(ge=0.0, le=1.0)
    detected_language: str = Field(
        description="ISO 639-1 code of the customer's message, e.g. en, af, zu, xh, st"
    )
    reply_text: str = Field(
        description=(
            "The message to send, in the customer's language. WhatsApp style: short "
            "paragraphs, no markdown headings, no emoji unless the customer used them."
        )
    )
    referenced_skus: list[str] = Field(
        default_factory=list,
        description="SKUs from the supplied catalogue that the reply relies on. Must be empty "
        "if the reply makes no product or price claim.",
    )
    qualification: QualificationSignals
    lead_score: int = Field(ge=0, le=100, description="0-100 buying-intent score")
    handover_required: bool
    handover_reason: HandoverReason = HandoverReason.NONE
    handover_note: str | None = Field(
        default=None, description="One-line brief for the human taking over"
    )
    suggested_next_action: str | None = None
    unanswered: bool = Field(
        default=False,
        description="True when the catalogue and profile did not contain the answer",
    )


class ConversationSummary(BaseModel):
    """Rolling summary so long threads do not resend the full history."""

    summary: str = Field(description="Third-person, factual, under 120 words")
    open_questions: list[str] = Field(default_factory=list)
    commitments_made: list[str] = Field(
        default_factory=list, description="Anything the business promised the customer"
    )


# ── Request / response envelopes for the HTTP layer ─────────────────────────


class InboundMessage(BaseModel):
    msisdn: str = Field(description="E.164, e.g. +27821234567")
    text: str
    display_name: str | None = None
    provider_message_id: str | None = None
    received_at: datetime | None = None
    channel: str = "whatsapp"


class SalesTurnResponse(BaseModel):
    conversation_id: uuid.UUID
    contact_id: uuid.UUID
    reply: SalesReply
    send_allowed: bool = Field(
        description="False when the contact opted out or the 24h window closed"
    )
    send_blocked_reason: str | None = None
    requires_template: bool = Field(
        default=False,
        description="True when outside Meta's 24h customer service window, so a paid "
        "approved template must be used instead of free-form text",
    )
    lead_id: uuid.UUID | None = None
