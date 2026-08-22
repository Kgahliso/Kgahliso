"""Structured contracts for the Finance & Collections agent."""

from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel, Field


class InvoiceIn(BaseModel):
    """One invoice as synced from the client's accounting package."""

    external_id: str
    number: str
    customer_name: str
    issue_date: date
    due_date: date
    total_cents: int
    amount_due_cents: int
    status: str = "open"
    currency: str = "ZAR"
    customer_msisdn: str | None = None
    customer_email: str | None = None
    dispute_reason: str | None = None


class SyncResult(BaseModel):
    created: int
    updated: int
    closed: int
    source: str


class WorklistItem(BaseModel):
    invoice_id: uuid.UUID
    number: str
    customer_name: str
    amount_due_cents: int
    days_overdue: int
    bucket: str
    stage: int
    stage_name: str
    tone: str
    priority: int
    reasons: list[str]
    prescription_note: str | None = None
    requires_human: bool


class SuppressedItem(BaseModel):
    invoice_id: uuid.UUID
    number: str
    reason: str


class WorklistOut(BaseModel):
    as_of: date
    total_outstanding_cents: int
    ageing: dict[str, int]
    chase: list[WorklistItem]
    suppressed: list[SuppressedItem]


class DunningMessage(BaseModel):
    """A single collections message, drafted but not yet sent."""

    channel: str = Field(description="whatsapp | email | sms")
    subject: str | None = Field(default=None, description="Email only; null for WhatsApp and SMS")
    body: str = Field(
        description="The message. States the invoice number, amount and due date exactly "
        "as supplied. No threats, no invented consequences."
    )
    tone_used: str
    includes_payment_details: bool
    requires_human_approval: bool
    approval_reason: str | None = None


class PaymentPromise(BaseModel):
    """A promise-to-pay extracted from a customer's reply."""

    promise_detected: bool
    promised_date: date | None = None
    promised_amount_cents: int | None = None
    is_partial: bool = False
    is_dispute: bool = Field(
        default=False, description="True when the customer disputes the invoice rather than delays"
    )
    dispute_summary: str | None = None
    requests_payment_plan: bool = False
    sentiment: str = Field(description="cooperative | evasive | hostile | confused")
    suggested_action: str
    confidence: float = Field(ge=0.0, le=1.0)


class ReconciliationMatch(BaseModel):
    """Bank line matched to an invoice."""

    bank_reference: str
    amount_cents: int
    matched_invoice_numbers: list[str]
    match_type: str = Field(description="exact | partial | multi_invoice | unmatched")
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str
    requires_review: bool


class ReconciliationOut(BaseModel):
    matches: list[ReconciliationMatch]
    unmatched_count: int
    review_count: int
