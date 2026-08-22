"""Tenant provisioning and configuration.

Used by the onboarding workflow: a signed n8n call creates the tenant, attaches
subscriptions, and stores integration credentials. There is no self-service
signup — Technocede provisions each client during the paid setup engagement.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.db import get_db
from app.deps import TenantContext, get_tenant
from app.models import (
    AgentSlug,
    AgentSubscription,
    SubscriptionStatus,
    Tenant,
    TenantCredential,
)
from app.security import CredentialCipher

router = APIRouter(prefix="/tenants", tags=["tenants"])


class TenantCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str
    registration_number: str | None = None
    vat_number: str | None = None
    paye_reference: str | None = None
    tax_reference: str | None = None
    bbbee_level: int | None = Field(default=None, ge=1, le=8)
    cidb_grading: str | None = None
    csd_supplier_number: str | None = None
    industry: str | None = None
    financial_year_end_month: int = Field(default=2, ge=1, le=12)
    profile: dict = Field(default_factory=dict)


class TenantOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    industry: str | None
    bbbee_level: int | None
    cidb_grading: str | None
    financial_year_end_month: int
    profile: dict
    agents: list[str]


class SubscriptionIn(BaseModel):
    agent: AgentSlug
    plan: str = "starter"
    status: SubscriptionStatus = SubscriptionStatus.TRIAL
    monthly_price_cents: int = 0
    included_units: int = 0
    config: dict = Field(default_factory=dict)


class CredentialIn(BaseModel):
    provider: str = Field(description="whatsapp | xero | sage | quickbooks | etenders | smtp")
    payload: dict = Field(description="Provider credential material — encrypted before storage")
    expires_at: datetime | None = None


def _to_out(tenant: Tenant, agents: list[str]) -> TenantOut:
    return TenantOut(
        id=tenant.id,
        slug=tenant.slug,
        name=tenant.name,
        industry=tenant.industry,
        bbbee_level=tenant.bbbee_level,
        cidb_grading=tenant.cidb_grading,
        financial_year_end_month=tenant.financial_year_end_month,
        profile=tenant.profile or {},
        agents=agents,
    )


@router.post("", response_model=TenantOut, status_code=status.HTTP_201_CREATED)
def create_tenant(payload: TenantCreate, db: Session = Depends(get_db)) -> TenantOut:
    existing = db.execute(select(Tenant).where(Tenant.slug == payload.slug)).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail="tenant slug already exists")

    tenant = Tenant(**payload.model_dump())
    db.add(tenant)
    db.flush()
    audit.record(
        db, tenant_id=tenant.id, agent="platform", action="tenant.created", actor="technocede"
    )
    return _to_out(tenant, [])


@router.get("/me", response_model=TenantOut)
def read_tenant(ctx: TenantContext = Depends(get_tenant)) -> TenantOut:
    agents = ctx.db.execute(
        select(AgentSubscription.agent).where(AgentSubscription.tenant_id == ctx.id)
    ).scalars()
    return _to_out(ctx.tenant, [a.value for a in agents])


@router.put("/me/profile", response_model=TenantOut)
def update_profile(profile: dict, ctx: TenantContext = Depends(get_tenant)) -> TenantOut:
    """Replace the agent-facing profile.

    The profile is part of the cached prompt prefix, so an edit here invalidates
    that tenant's cache once — which is the intended trade-off for the client
    being able to change their tone of voice without a deploy.
    """
    ctx.tenant.profile = profile
    ctx.db.flush()
    audit.record(
        ctx.db,
        tenant_id=ctx.id,
        agent="platform",
        action="tenant.profile_updated",
        actor="technocede",
        detail={"keys": sorted(profile.keys())},
    )
    agents = ctx.db.execute(
        select(AgentSubscription.agent).where(AgentSubscription.tenant_id == ctx.id)
    ).scalars()
    return _to_out(ctx.tenant, [a.value for a in agents])


@router.post("/me/subscriptions", status_code=status.HTTP_201_CREATED)
def upsert_subscription(
    payload: SubscriptionIn, ctx: TenantContext = Depends(get_tenant)
) -> dict:
    sub = ctx.db.execute(
        select(AgentSubscription).where(
            AgentSubscription.tenant_id == ctx.id, AgentSubscription.agent == payload.agent
        )
    ).scalar_one_or_none()

    if sub is None:
        sub = AgentSubscription(tenant_id=ctx.id, agent=payload.agent)
        ctx.db.add(sub)

    sub.plan = payload.plan
    sub.status = payload.status
    sub.monthly_price_cents = payload.monthly_price_cents
    sub.included_units = payload.included_units
    sub.config = payload.config
    if payload.status == SubscriptionStatus.ACTIVE and sub.activated_at is None:
        sub.activated_at = datetime.now(UTC)

    ctx.db.flush()
    audit.record(
        ctx.db,
        tenant_id=ctx.id,
        agent="platform",
        action="subscription.upserted",
        subject_ref=payload.agent.value,
        actor="technocede",
        detail={"plan": payload.plan, "status": payload.status.value},
    )
    return {"agent": payload.agent.value, "plan": sub.plan, "status": sub.status.value}


@router.put("/me/credentials", status_code=status.HTTP_204_NO_CONTENT)
def store_credential(payload: CredentialIn, ctx: TenantContext = Depends(get_tenant)) -> None:
    """Encrypt and store a third-party credential.

    The plaintext is never logged and never returned by any endpoint — workflows
    that need it call the integration service, which decrypts in-process.
    """
    cipher = CredentialCipher()
    row = ctx.db.execute(
        select(TenantCredential).where(
            TenantCredential.tenant_id == ctx.id, TenantCredential.provider == payload.provider
        )
    ).scalar_one_or_none()

    if row is None:
        row = TenantCredential(tenant_id=ctx.id, provider=payload.provider)
        ctx.db.add(row)

    row.ciphertext = cipher.encrypt(payload.payload)
    row.expires_at = payload.expires_at
    ctx.db.flush()

    audit.record(
        ctx.db,
        tenant_id=ctx.id,
        agent="platform",
        action="credential.stored",
        subject_ref=payload.provider,
        actor="technocede",
        detail={"fields": sorted(payload.payload.keys())},  # keys only, never values
    )
