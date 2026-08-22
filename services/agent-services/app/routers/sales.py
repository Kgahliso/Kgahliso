"""HTTP surface for the Sales & WhatsApp agent."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app import audit
from app.agents.sales.schemas import ConversationSummary, InboundMessage, SalesTurnResponse
from app.agents.sales.service import SalesAgent
from app.deps import TenantContext, require_agent
from app.llm import LLMClient, get_llm
from app.models import AgentSlug, CatalogueItem, Conversation, ConversationState

router = APIRouter(prefix="/sales", tags=["sales"])
_tenant = require_agent(AgentSlug.SALES)


@router.post("/inbound", response_model=SalesTurnResponse)
def handle_inbound(
    inbound: InboundMessage,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> SalesTurnResponse:
    """Process one customer message and return a draft reply plus send guardrails.

    The workflow is responsible for actually delivering ``reply.reply_text`` —
    but only if ``send_allowed`` is true, and via a template if
    ``requires_template`` is true.
    """
    return SalesAgent(ctx, llm).handle_inbound(inbound)


@router.post("/conversations/{conversation_id}/summary", response_model=ConversationSummary)
def summarise(
    conversation_id: uuid.UUID,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> ConversationSummary:
    return SalesAgent(ctx, llm).summarise(conversation_id)


class TakeoverIn(BaseModel):
    agent_name: str
    note: str | None = None


@router.post("/conversations/{conversation_id}/takeover")
def takeover(
    conversation_id: uuid.UUID, payload: TakeoverIn, ctx: TenantContext = Depends(_tenant)
) -> dict:
    """A human claims the thread. The agent stops replying until released."""
    conversation = ctx.db.execute(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.tenant_id == ctx.id
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status_code=404, detail="conversation not found")

    conversation.state = ConversationState.HUMAN
    ctx.db.flush()
    audit.record(
        ctx.db,
        tenant_id=ctx.id,
        agent="sales",
        action="conversation.takeover",
        subject_ref=str(conversation_id),
        actor=payload.agent_name,
        detail={"note": payload.note},
    )
    return {"conversation_id": str(conversation_id), "state": conversation.state.value}


@router.post("/conversations/{conversation_id}/release")
def release(
    conversation_id: uuid.UUID, payload: TakeoverIn, ctx: TenantContext = Depends(_tenant)
) -> dict:
    """Hand the thread back to the agent."""
    conversation = ctx.db.execute(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.tenant_id == ctx.id
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status_code=404, detail="conversation not found")

    conversation.state = ConversationState.BOT
    conversation.escalated_at = None
    conversation.escalation_reason = None
    ctx.db.flush()
    audit.record(
        ctx.db,
        tenant_id=ctx.id,
        agent="sales",
        action="conversation.released",
        subject_ref=str(conversation_id),
        actor=payload.agent_name,
    )
    return {"conversation_id": str(conversation_id), "state": conversation.state.value}


class CatalogueItemIn(BaseModel):
    sku: str
    name: str
    description: str | None = None
    price_cents: int | None = None
    price_includes_vat: bool = True
    unit: str | None = None
    in_stock: bool = True
    lead_time_days: int | None = None
    active: bool = True


@router.put("/catalogue")
def replace_catalogue(
    items: list[CatalogueItemIn], ctx: TenantContext = Depends(_tenant)
) -> dict:
    """Upsert the tenant catalogue.

    Called by the nightly sync workflow from the client's spreadsheet, Shopify
    or accounting package. Items absent from the payload are deactivated rather
    than deleted, so a broken sync cannot silently erase a client's price list.
    """
    incoming = {i.sku: i for i in items}
    existing = {
        row.sku: row
        for row in ctx.db.execute(
            select(CatalogueItem).where(CatalogueItem.tenant_id == ctx.id)
        ).scalars()
    }

    created = updated = deactivated = 0
    for sku, item in incoming.items():
        row = existing.get(sku)
        if row is None:
            ctx.db.add(CatalogueItem(tenant_id=ctx.id, **item.model_dump()))
            created += 1
        else:
            for field, value in item.model_dump().items():
                setattr(row, field, value)
            updated += 1

    for sku, row in existing.items():
        if sku not in incoming and row.active:
            row.active = False
            deactivated += 1

    ctx.db.flush()
    audit.record(
        ctx.db,
        tenant_id=ctx.id,
        agent="sales",
        action="catalogue.synced",
        detail={"created": created, "updated": updated, "deactivated": deactivated},
    )
    return {"created": created, "updated": updated, "deactivated": deactivated}
