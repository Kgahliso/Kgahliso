"""Multi-tenant ORM schema.

Design rules that hold across every table:

* Every business row carries ``tenant_id``. There is no shared/global business
  data — a tenant's rows are only ever reachable through a tenant-scoped query
  (see ``app.deps.TenantContext``).
* Money is stored as integer **cents in ZAR**. Floats never touch a balance.
* Timestamps are timezone-aware UTC. Presentation converts to Africa/Johannesburg.
* Anything that could carry personal information is listed in
  ``docs/popia-compliance.md`` with a retention rule.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


# ─────────────────────────────────────────────────────────────────────────────
# Tenancy
# ─────────────────────────────────────────────────────────────────────────────


class AgentSlug(str, enum.Enum):
    SALES = "sales"
    TENDER = "tender"
    COLLECTIONS = "collections"
    COMPLIANCE = "compliance"
    INSIGHTS = "insights"


class SubscriptionStatus(str, enum.Enum):
    TRIAL = "trial"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"


class Tenant(Base, TimestampMixin):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)

    # South African company identifiers
    registration_number: Mapped[str | None] = mapped_column(String(32))  # CIPC, e.g. 2019/123456/07
    vat_number: Mapped[str | None] = mapped_column(String(16))
    paye_reference: Mapped[str | None] = mapped_column(String(16))
    tax_reference: Mapped[str | None] = mapped_column(String(16))
    bbbee_level: Mapped[int | None] = mapped_column(Integer)
    cidb_grading: Mapped[str | None] = mapped_column(String(16))  # e.g. "5CE"
    csd_supplier_number: Mapped[str | None] = mapped_column(String(32))

    industry: Mapped[str | None] = mapped_column(String(128))
    timezone: Mapped[str] = mapped_column(String(64), default="Africa/Johannesburg", nullable=False)
    financial_year_end_month: Mapped[int] = mapped_column(Integer, default=2, nullable=False)

    # Free-form per-tenant configuration consumed by the agents (tone of voice,
    # escalation numbers, working hours, catalogue URL, ...).
    profile: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)

    subscriptions: Mapped[list[AgentSubscription]] = relationship(back_populates="tenant")


class AgentSubscription(Base, TimestampMixin):
    """One row per agent a tenant has bought. Drives entitlement checks."""

    __tablename__ = "agent_subscriptions"
    __table_args__ = (UniqueConstraint("tenant_id", "agent", name="uq_subscription_tenant_agent"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent: Mapped[AgentSlug] = mapped_column(Enum(AgentSlug, name="agent_slug"), nullable=False)
    plan: Mapped[str] = mapped_column(String(32), default="starter", nullable=False)
    status: Mapped[SubscriptionStatus] = mapped_column(
        Enum(SubscriptionStatus, name="subscription_status"),
        default=SubscriptionStatus.TRIAL,
        nullable=False,
    )
    monthly_price_cents: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    included_units: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    config: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)

    tenant: Mapped[Tenant] = relationship(back_populates="subscriptions")


class TenantCredential(Base, TimestampMixin):
    """Third-party credentials (Xero, WhatsApp, SARS eFiling) encrypted at rest."""

    __tablename__ = "tenant_credentials"
    __table_args__ = (
        UniqueConstraint("tenant_id", "provider", name="uq_credential_tenant_provider"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditEvent(Base):
    """Append-only record of every agent decision and outbound action.

    POPIA s19 accountability and our own support burden both depend on this:
    when a client asks "why did the bot say that to my customer", this table
    answers it.
    """

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    agent: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(64), default="agent", nullable=False)
    subject_ref: Mapped[str | None] = mapped_column(String(128))
    outcome: Mapped[str] = mapped_column(String(32), default="ok", nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    llm_model: Mapped[str | None] = mapped_column(String(64))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ─────────────────────────────────────────────────────────────────────────────
# Shared customer records (Sales + Collections both touch these)
# ─────────────────────────────────────────────────────────────────────────────


class ConsentBasis(str, enum.Enum):
    """POPIA s11 lawful basis for processing, recorded per contact."""

    CONSENT = "consent"          # explicit opt-in captured
    CONTRACT = "contract"        # necessary to perform a contract
    LEGAL_OBLIGATION = "legal_obligation"
    LEGITIMATE_INTEREST = "legitimate_interest"
    EXISTING_CUSTOMER = "existing_customer"  # s69(3) carve-out for direct marketing


class Contact(Base, TimestampMixin):
    __tablename__ = "contacts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "msisdn", name="uq_contact_tenant_msisdn"),
        Index("ix_contact_tenant_email", "tenant_id", "email"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    msisdn: Mapped[str | None] = mapped_column(String(20))  # E.164, e.g. +27821234567
    email: Mapped[str | None] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(255))
    company_name: Mapped[str | None] = mapped_column(String(255))
    preferred_language: Mapped[str] = mapped_column(String(8), default="en", nullable=False)

    consent_basis: Mapped[ConsentBasis] = mapped_column(
        Enum(ConsentBasis, name="consent_basis"),
        default=ConsentBasis.LEGITIMATE_INTEREST,
        nullable=False,
    )
    consent_source: Mapped[str | None] = mapped_column(String(255))
    consent_captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    opted_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    attributes: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)

    @property
    def is_contactable(self) -> bool:
        return self.opted_out_at is None


# ─────────────────────────────────────────────────────────────────────────────
# Agent 1 — Sales & WhatsApp
# ─────────────────────────────────────────────────────────────────────────────


class ConversationState(str, enum.Enum):
    BOT = "bot"                     # agent is handling it
    AWAITING_HUMAN = "awaiting_human"  # escalated, waiting for a person
    HUMAN = "human"                 # a person has taken over
    CLOSED = "closed"


class Conversation(Base, TimestampMixin):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversation_tenant_state", "tenant_id", "state"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contact_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(32), default="whatsapp", nullable=False)
    state: Mapped[ConversationState] = mapped_column(
        Enum(ConversationState, name="conversation_state"),
        default=ConversationState.BOT,
        nullable=False,
    )
    # Meta's customer service window: free-form replies are only allowed within
    # 24h of the customer's last inbound message. After that a paid template is
    # required. We track it rather than discovering it through failed sends.
    last_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    escalation_reason: Mapped[str | None] = mapped_column(String(255))
    summary: Mapped[str | None] = mapped_column(Text)

    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation", order_by="Message.created_at"
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_message_conversation_created", "conversation_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    direction: Mapped[str] = mapped_column(String(8), nullable=False)  # inbound | outbound
    author: Mapped[str] = mapped_column(String(16), default="agent", nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    provider_message_id: Mapped[str | None] = mapped_column(String(128))
    template_name: Mapped[str | None] = mapped_column(String(128))
    intent: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class LeadStage(str, enum.Enum):
    NEW = "new"
    QUALIFYING = "qualifying"
    QUALIFIED = "qualified"
    QUOTED = "quoted"
    WON = "won"
    LOST = "lost"
    DISQUALIFIED = "disqualified"


class Lead(Base, TimestampMixin):
    __tablename__ = "leads"
    __table_args__ = (Index("ix_lead_tenant_stage", "tenant_id", "stage"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contact_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    stage: Mapped[LeadStage] = mapped_column(
        Enum(LeadStage, name="lead_stage"), default=LeadStage.NEW, nullable=False
    )
    score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 0-100
    source: Mapped[str | None] = mapped_column(String(64))
    product_interest: Mapped[str | None] = mapped_column(String(255))
    estimated_value_cents: Mapped[int | None] = mapped_column(BigInteger)
    qualification: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    lost_reason: Mapped[str | None] = mapped_column(String(255))


class CatalogueItem(Base, TimestampMixin):
    """Grounding data for the sales agent — it may only quote from this table."""

    __tablename__ = "catalogue_items"
    __table_args__ = (UniqueConstraint("tenant_id", "sku", name="uq_catalogue_tenant_sku"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sku: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    price_cents: Mapped[int | None] = mapped_column(BigInteger)
    price_includes_vat: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    unit: Mapped[str | None] = mapped_column(String(32))
    in_stock: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


# ─────────────────────────────────────────────────────────────────────────────
# Agent 2 — Tender Intelligence
# ─────────────────────────────────────────────────────────────────────────────


class BidDecision(str, enum.Enum):
    BID = "bid"
    NO_BID = "no_bid"
    REVIEW = "review"


class Tender(Base, TimestampMixin):
    __tablename__ = "tenders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "source", "reference", name="uq_tender_tenant_source_ref"),
        Index("ix_tender_tenant_closing", "tenant_id", "closing_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False)  # etenders, municipality, ...
    reference: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    buyer: Mapped[str | None] = mapped_column(String(255))
    province: Mapped[str | None] = mapped_column(String(64))
    category: Mapped[str | None] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    briefing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    briefing_compulsory: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    estimated_value_cents: Mapped[int | None] = mapped_column(BigInteger)
    preference_system: Mapped[str | None] = mapped_column(String(8))  # "80/20" or "90/10"
    required_cidb_grading: Mapped[str | None] = mapped_column(String(16))
    documents_url: Mapped[str | None] = mapped_column(Text)
    raw: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)

    assessment: Mapped[TenderAssessment | None] = relationship(
        back_populates="tender", uselist=False
    )


class TenderAssessment(Base, TimestampMixin):
    __tablename__ = "tender_assessments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    tender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenders.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    fit_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 0-100
    decision: Mapped[BidDecision] = mapped_column(
        Enum(BidDecision, name="bid_decision"), default=BidDecision.REVIEW, nullable=False
    )
    estimated_preference_points: Mapped[float | None] = mapped_column(Numeric(5, 2))
    disqualifiers: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    strengths: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    gaps: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    required_documents: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[str | None] = mapped_column(String(128))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    tender: Mapped[Tender] = relationship(back_populates="assessment")


# ─────────────────────────────────────────────────────────────────────────────
# Agent 3 — Finance & Collections
# ─────────────────────────────────────────────────────────────────────────────


class InvoiceStatus(str, enum.Enum):
    DRAFT = "draft"
    OPEN = "open"
    PART_PAID = "part_paid"
    PAID = "paid"
    WRITTEN_OFF = "written_off"
    DISPUTED = "disputed"


class Invoice(Base, TimestampMixin):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("tenant_id", "source", "external_id", name="uq_invoice_tenant_external"),
        Index("ix_invoice_tenant_status_due", "tenant_id", "status", "due_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("contacts.id", ondelete="SET NULL")
    )
    source: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)  # xero, sage
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    issue_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="ZAR", nullable=False)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    amount_due_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[InvoiceStatus] = mapped_column(
        Enum(InvoiceStatus, name="invoice_status"), default=InvoiceStatus.OPEN, nullable=False
    )
    dispute_reason: Mapped[str | None] = mapped_column(Text)
    last_contacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    collection_stage: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class CollectionAction(Base):
    """Every dunning touch, so we can prove what was sent and when."""

    __tablename__ = "collection_actions"
    __table_args__ = (Index("ix_collection_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[int] = mapped_column(Integer, nullable=False)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    # Wide enough for the longest label in ageing.STAGE_TONE.
    tone: Mapped[str] = mapped_column(String(64), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(128))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PromiseToPay(Base, TimestampMixin):
    __tablename__ = "promises_to_pay"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    promised_date: Mapped[date] = mapped_column(Date, nullable=False)
    promised_amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    captured_from: Mapped[str] = mapped_column(String(32), default="whatsapp", nullable=False)
    kept: Mapped[bool | None] = mapped_column(Boolean)
    notes: Mapped[str | None] = mapped_column(Text)


# ─────────────────────────────────────────────────────────────────────────────
# Agent 4 — SARS & Compliance
# ─────────────────────────────────────────────────────────────────────────────


class ObligationStatus(str, enum.Enum):
    UPCOMING = "upcoming"
    DUE_SOON = "due_soon"
    OVERDUE = "overdue"
    SUBMITTED = "submitted"
    NOT_APPLICABLE = "not_applicable"


class ObligationInstance(Base, TimestampMixin):
    """A concrete filing/payment a tenant owes, generated by the deadline engine."""

    __tablename__ = "obligation_instances"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "obligation_code", "period_key", name="uq_obligation_tenant_code_period"
        ),
        Index("ix_obligation_tenant_due", "tenant_id", "due_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    obligation_code: Mapped[str] = mapped_column(String(32), nullable=False)  # VAT201, EMP201, ...
    authority: Mapped[str] = mapped_column(String(32), default="SARS", nullable=False)
    period_key: Mapped[str] = mapped_column(String(32), nullable=False)  # 2026-03, 2026H1, FY2026
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[ObligationStatus] = mapped_column(
        Enum(ObligationStatus, name="obligation_status"),
        default=ObligationStatus.UPCOMING,
        nullable=False,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reference: Mapped[str | None] = mapped_column(String(128))
    amount_cents: Mapped[int | None] = mapped_column(BigInteger)
    checklist: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)


# ─────────────────────────────────────────────────────────────────────────────
# Agent 5 — Executive Business Intelligence
# ─────────────────────────────────────────────────────────────────────────────


class KpiSnapshot(Base):
    """Point-in-time metric values. One row per (tenant, metric, as_of)."""

    __tablename__ = "kpi_snapshots"
    __table_args__ = (
        UniqueConstraint("tenant_id", "metric", "as_of", name="uq_kpi_tenant_metric_asof"),
        Index("ix_kpi_tenant_asof", "tenant_id", "as_of"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[float] = mapped_column(Numeric(18, 4), nullable=False)
    unit: Mapped[str] = mapped_column(String(16), default="zar", nullable=False)
    dimensions: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ExecutiveBrief(Base):
    __tablename__ = "executive_briefs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    period: Mapped[str] = mapped_column(String(32), nullable=False)  # weekly, monthly
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    headline: Mapped[str] = mapped_column(Text, nullable=False)
    narrative: Mapped[str] = mapped_column(Text, nullable=False)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    alerts: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    actions: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
