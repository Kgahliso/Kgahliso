"""HTTP surface for the Finance & Collections agent."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.agents.collections.schemas import (
    DunningMessage,
    InvoiceIn,
    PaymentPromise,
    ReconciliationOut,
    SyncResult,
    WorklistOut,
)
from app.agents.collections.service import CollectionsAgent
from app.deps import TenantContext, require_agent
from app.llm import LLMClient, get_llm
from app.models import AgentSlug

router = APIRouter(prefix="/collections", tags=["collections"])
_tenant = require_agent(AgentSlug.COLLECTIONS)


class SyncIn(BaseModel):
    source: str = Field(description="xero | sage | quickbooks | zoho | csv | manual")
    invoices: list[InvoiceIn]


@router.post("/sync", response_model=SyncResult)
def sync(
    payload: SyncIn, ctx: TenantContext = Depends(_tenant), llm: LLMClient = Depends(get_llm)
) -> SyncResult:
    """Upsert the debtors book from the client's accounting package."""
    return CollectionsAgent(ctx, llm).sync_invoices(payload.source, payload.invoices)


@router.get("/worklist", response_model=WorklistOut)
def worklist(
    as_of: date | None = None,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> WorklistOut:
    """Who to chase today, and — just as importantly — who not to and why.

    Pure arithmetic; no model call, so it is cheap enough to run on every
    dashboard load.
    """
    return CollectionsAgent(ctx, llm).worklist(as_of)


class DraftIn(BaseModel):
    channel: str = "whatsapp"
    as_of: date | None = None


@router.post("/invoices/{invoice_id}/draft", response_model=DunningMessage)
def draft(
    invoice_id: uuid.UUID,
    payload: DraftIn,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> DunningMessage:
    try:
        return CollectionsAgent(ctx, llm).draft_message(
            invoice_id, channel=payload.channel, as_of=payload.as_of
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class MarkSentIn(BaseModel):
    action_id: uuid.UUID
    approved_by: str


@router.post("/invoices/{invoice_id}/sent")
def mark_sent(
    invoice_id: uuid.UUID,
    payload: MarkSentIn,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> dict:
    """Confirm delivery. Called by the workflow after the send succeeds."""
    return CollectionsAgent(ctx, llm).mark_sent(
        invoice_id, action_id=payload.action_id, approved_by=payload.approved_by
    )


class ReplyIn(BaseModel):
    text: str


@router.post("/invoices/{invoice_id}/reply", response_model=PaymentPromise)
def interpret_reply(
    invoice_id: uuid.UUID,
    payload: ReplyIn,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> PaymentPromise:
    """Extract a promise-to-pay, a dispute, or a payment-plan request from a reply."""
    return CollectionsAgent(ctx, llm).interpret_reply(invoice_id, payload.text)


@router.post("/promises/review")
def review_promises(
    as_of: date | None = None,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> dict:
    """Nightly: mark promises kept or broken so broken ones re-enter the worklist."""
    return CollectionsAgent(ctx, llm).review_promises(as_of)


class ReconcileIn(BaseModel):
    bank_lines: list[dict] = Field(
        description="Statement lines: date, reference/description, amount in cents"
    )


@router.post("/reconcile", response_model=ReconciliationOut)
def reconcile(
    payload: ReconcileIn,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> ReconciliationOut:
    return CollectionsAgent(ctx, llm).reconcile(payload.bank_lines)
