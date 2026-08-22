"""Shared FastAPI dependencies: tenant resolution and entitlement checks."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AgentSlug, AgentSubscription, SubscriptionStatus, Tenant


@dataclass
class TenantContext:
    """Everything a request needs to know about who it is acting for."""

    tenant: Tenant
    db: Session

    @property
    def id(self) -> uuid.UUID:
        return self.tenant.id

    def profile_value(self, key: str, default: object = None) -> object:
        return (self.tenant.profile or {}).get(key, default)


def get_tenant(
    x_tenant_id: str = Header(..., description="Tenant UUID or slug"),
    db: Session = Depends(get_db),
) -> TenantContext:
    """Resolve the calling tenant from the ``X-Tenant-Id`` header.

    Accepts a UUID or a slug so workflow authors can write the readable form.
    """
    stmt = select(Tenant)
    try:
        stmt = stmt.where(Tenant.id == uuid.UUID(x_tenant_id))
    except ValueError:
        stmt = stmt.where(Tenant.slug == x_tenant_id)

    tenant = db.execute(stmt).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="unknown tenant")
    return TenantContext(tenant=tenant, db=db)


def require_agent(agent: AgentSlug):
    """Dependency factory enforcing that the tenant has bought this agent.

    Entitlement lives in the same request path as the work itself, so an
    unsubscribed tenant cannot reach an agent by calling its endpoint directly.
    """

    def _check(ctx: TenantContext = Depends(get_tenant)) -> TenantContext:
        subscription = ctx.db.execute(
            select(AgentSubscription).where(
                AgentSubscription.tenant_id == ctx.id,
                AgentSubscription.agent == agent,
            )
        ).scalar_one_or_none()

        if subscription is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"tenant is not subscribed to the {agent.value} agent",
            )
        if subscription.status in {SubscriptionStatus.SUSPENDED, SubscriptionStatus.CANCELLED}:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=f"{agent.value} subscription is {subscription.status.value}",
            )
        return ctx

    return _check
