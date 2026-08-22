"""HTTP surface for the Tender Intelligence & Response agent."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agents.tender.schemas import (
    PricingScenarioIn,
    TenderAssessmentOut,
    TenderIn,
    TenderResponseDraft,
)
from app.agents.tender.service import TenderAgent
from app.deps import TenantContext, require_agent
from app.llm import LLMClient, get_llm
from app.models import AgentSlug, BidDecision, Tender, TenderAssessment

router = APIRouter(prefix="/tenders", tags=["tenders"])
_tenant = require_agent(AgentSlug.TENDER)


class IngestIn(TenderIn):
    document_text: str | None = Field(
        default=None,
        description="Full advert or bid document text. When supplied, the agent extracts "
        "structured requirements from it as part of the assessment.",
    )
    assess: bool = True


@router.post("/ingest", response_model=TenderAssessmentOut | dict)
def ingest(
    payload: IngestIn,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
):
    """Ingest one tender and, by default, assess it immediately.

    Idempotent: the hourly scraper re-sends everything it can see.
    """
    agent = TenderAgent(ctx, llm)
    tender = agent.ingest(TenderIn(**payload.model_dump(exclude={"document_text", "assess"})))
    if not payload.assess:
        return {"tender_id": str(tender.id), "reference": tender.reference, "assessed": False}
    return agent.assess(tender, document_text=payload.document_text)


@router.post("/{tender_id}/assess", response_model=TenderAssessmentOut)
def assess(
    tender_id: uuid.UUID,
    document_text: str | None = None,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> TenderAssessmentOut:
    tender = ctx.db.execute(
        select(Tender).where(Tender.id == tender_id, Tender.tenant_id == ctx.id)
    ).scalar_one_or_none()
    if tender is None:
        raise HTTPException(status_code=404, detail="tender not found")
    return TenderAgent(ctx, llm).assess(tender, document_text=document_text)


class PipelineItem(BaseModel):
    tender_id: uuid.UUID
    reference: str
    title: str
    buyer: str | None
    closing_at: datetime | None
    days_to_close: int | None
    fit_score: int
    decision: BidDecision
    disqualifiers: list


@router.get("/pipeline", response_model=list[PipelineItem])
def pipeline(
    min_score: int = 0,
    decision: BidDecision | None = None,
    days: int = 60,
    ctx: TenantContext = Depends(_tenant),
) -> list[PipelineItem]:
    """Open, assessed tenders worth the client's attention.

    Drives the weekly digest and the dashboard. Closed tenders are excluded —
    a bid pipeline full of expired adverts is worse than no pipeline.
    """
    now = datetime.now(UTC)
    horizon = now + timedelta(days=days)

    stmt = (
        select(Tender, TenderAssessment)
        .join(TenderAssessment, TenderAssessment.tender_id == Tender.id)
        .where(
            Tender.tenant_id == ctx.id,
            Tender.closing_at.is_not(None),
            Tender.closing_at > now,
            Tender.closing_at <= horizon,
            TenderAssessment.fit_score >= min_score,
        )
        .order_by(Tender.closing_at)
    )
    if decision is not None:
        stmt = stmt.where(TenderAssessment.decision == decision)

    out: list[PipelineItem] = []
    for tender, assessment in ctx.db.execute(stmt).all():
        closing = tender.closing_at
        if closing is not None and closing.tzinfo is None:
            closing = closing.replace(tzinfo=UTC)
        out.append(
            PipelineItem(
                tender_id=tender.id,
                reference=tender.reference,
                title=tender.title,
                buyer=tender.buyer,
                closing_at=closing,
                days_to_close=(closing - now).days if closing else None,
                fit_score=assessment.fit_score,
                decision=assessment.decision,
                disqualifiers=assessment.disqualifiers,
            )
        )
    return out


@router.post("/{tender_id}/pricing", response_model=dict)
def pricing(
    tender_id: uuid.UUID,
    payload: PricingScenarioIn,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> dict:
    """Model preference points at a candidate price. Pure arithmetic, no LLM."""
    tender = ctx.db.execute(
        select(Tender).where(Tender.id == tender_id, Tender.tenant_id == ctx.id)
    ).scalar_one_or_none()
    if tender is None:
        raise HTTPException(status_code=404, detail="tender not found")

    if payload.estimated_value_cents is None:
        payload = payload.model_copy(update={"estimated_value_cents": tender.estimated_value_cents})
    return TenderAgent(ctx, llm).price_scenario(payload)


class DraftIn(BaseModel):
    required_sections: list[str] = Field(
        description="Section headings the buyer asked for, in the buyer's own order and wording"
    )
    document_text: str | None = None


@router.post("/{tender_id}/draft", response_model=TenderResponseDraft)
def draft(
    tender_id: uuid.UUID,
    payload: DraftIn,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> TenderResponseDraft:
    """Draft the narrative sections. Always a first draft for a human to finish."""
    return TenderAgent(ctx, llm).draft_response(
        tender_id,
        required_sections=payload.required_sections,
        document_text=payload.document_text,
    )
