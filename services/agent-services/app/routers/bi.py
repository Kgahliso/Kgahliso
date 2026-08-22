"""HTTP surface for the Executive Business Intelligence agent."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends

from app.agents.insights.schemas import AskIn, AskOut, ExecutiveBriefOut
from app.agents.insights.service import InsightsAgent
from app.deps import TenantContext, require_agent
from app.llm import LLMClient, get_llm
from app.models import AgentSlug

router = APIRouter(prefix="/insights", tags=["insights"])
_tenant = require_agent(AgentSlug.INSIGHTS)


@router.post("/brief", response_model=ExecutiveBriefOut)
def brief(
    as_of: date | None = None,
    period_days: int = 7,
    persist: bool = True,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> ExecutiveBriefOut:
    """The weekly (or monthly) executive brief.

    Metrics are computed across every agent the tenant subscribes to; the model
    only narrates them. ``coverage_note`` tells the client what the brief does
    not cover, so a thin week is never mistaken for a quiet business.
    """
    return InsightsAgent(ctx, llm).brief(as_of=as_of, period_days=period_days, persist=persist)


@router.post("/ask", response_model=AskOut)
def ask(
    payload: AskIn,
    as_of: date | None = None,
    period_days: int = 30,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> AskOut:
    """Ask a question about the business, answered only from its own numbers."""
    return InsightsAgent(ctx, llm).ask(payload.question, as_of=as_of, period_days=period_days)


@router.post("/briefs/{brief_id}/delivered")
def mark_delivered(
    brief_id: uuid.UUID,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> dict:
    return InsightsAgent(ctx, llm).mark_delivered(brief_id)
