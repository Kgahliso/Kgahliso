"""HTTP surface for the SARS & Compliance Intelligence agent."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException

from app.agents.compliance.schemas import (
    CalendarOut,
    ComplianceBriefing,
    ComplianceProfileIn,
    SubmissionIn,
)
from app.agents.compliance.service import ComplianceAgent
from app.deps import TenantContext, require_agent
from app.llm import LLMClient, get_llm
from app.models import AgentSlug

router = APIRouter(prefix="/compliance", tags=["compliance"])
_tenant = require_agent(AgentSlug.COMPLIANCE)


@router.get("/calendar", response_model=CalendarOut)
def calendar(
    as_of: date | None = None,
    horizon_days: int = 180,
    lookback_days: int = 90,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> CalendarOut:
    """The tenant's statutory calendar. Pure arithmetic — no model call.

    Lookback is on by default: a client who onboards mid-year needs to see what
    they have already missed, not only what is coming.
    """
    return ComplianceAgent(ctx, llm).calendar(
        as_of=as_of, horizon_days=horizon_days, lookback_days=lookback_days
    )


@router.post("/calendar/preview", response_model=CalendarOut)
def preview(
    profile: ComplianceProfileIn,
    as_of: date | None = None,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> CalendarOut:
    """What-if against a supplied profile. Used during onboarding to confirm
    the client's VAT category and year end before we go live."""
    return ComplianceAgent(ctx, llm).calendar(as_of=as_of, override=profile)


@router.post("/briefing", response_model=ComplianceBriefing)
def briefing(
    as_of: date | None = None,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> ComplianceBriefing:
    """Plain-English briefing for the owner, built strictly from the calendar."""
    agent = ComplianceAgent(ctx, llm)
    return agent.briefing(agent.calendar(as_of=as_of))


@router.get("/reminders")
def reminders(
    as_of: date | None = None,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> list[dict]:
    """Which obligations the reminder cadence says to nudge about today."""
    return ComplianceAgent(ctx, llm).due_for_reminder(as_of)


@router.post("/submissions")
def mark_submitted(
    payload: SubmissionIn,
    ctx: TenantContext = Depends(_tenant),
    llm: LLMClient = Depends(get_llm),
) -> dict:
    """Record a filing so reminders stop for that period."""
    try:
        return ComplianceAgent(ctx, llm).mark_submitted(payload)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
