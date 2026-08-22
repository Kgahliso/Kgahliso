"""Structured contracts for the Tender Intelligence & Response agent."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models import BidDecision


class TenderIn(BaseModel):
    """A tender as scraped or forwarded, before normalisation."""

    source: str = Field(description="etenders, municipality name, email, manual")
    reference: str
    title: str
    buyer: str | None = None
    province: str | None = None
    category: str | None = None
    description: str | None = None
    published_at: datetime | None = None
    closing_at: datetime | None = None
    briefing_at: datetime | None = None
    briefing_compulsory: bool = False
    estimated_value_cents: int | None = None
    required_cidb_grading: str | None = None
    documents_url: str | None = None
    raw: dict = Field(default_factory=dict)


class TenderExtraction(BaseModel):
    """What the model pulls out of an unstructured bid advert or document.

    Every field is optional because bid adverts are inconsistent, and a
    confidently wrong closing date is worse than a missing one.
    """

    summary: str = Field(description="Two sentences: what is being bought, and for whom")
    scope_items: list[str] = Field(
        default_factory=list, description="Discrete deliverables named in the scope"
    )
    required_cidb_grading: str | None = Field(
        default=None, description="e.g. '5CE'. Null if the document does not state one."
    )
    is_construction: bool = Field(description="True if this is CIDB-regulated construction work")
    has_local_content_requirement: bool = Field(
        description="True if SATS 1286 / local production and content is mentioned"
    )
    functionality_criteria: list[str] = Field(
        default_factory=list,
        description="Functionality/technical scoring criteria and their weights, verbatim",
    )
    minimum_functionality_threshold: int | None = Field(
        default=None, description="Minimum functionality score to proceed, if stated"
    )
    specific_goal_points_available: float | None = Field(
        default=None, description="Specific goal points on offer per the bid document"
    )
    mandatory_returnables: list[str] = Field(
        default_factory=list, description="Documents the advert says are mandatory"
    )
    red_flags: list[str] = Field(
        default_factory=list,
        description="Anything unusual: short turnaround, restrictive specs, "
        "onerous penalties, unclear scope",
    )
    extraction_confidence: float = Field(ge=0.0, le=1.0)


class BidRecommendation(BaseModel):
    """The bid/no-bid call presented to the client."""

    decision: BidDecision
    headline: str = Field(description="One line an owner can read on their phone")
    rationale: str = Field(description="Under 150 words, plain English, no hedging")
    win_themes: list[str] = Field(
        default_factory=list, description="What this company should lead with if they bid"
    )
    key_risks: list[str] = Field(default_factory=list)
    effort_estimate_hours: int | None = Field(
        default=None, description="Realistic hours to assemble a compliant bid pack"
    )


class TenderAssessmentOut(BaseModel):
    tender_id: uuid.UUID
    reference: str
    title: str
    closing_at: datetime | None
    fit_score: int
    decision: BidDecision
    disqualifiers: list[str]
    strengths: list[str]
    gaps: list[str]
    score_breakdown: dict[str, int]
    required_documents: list[dict]
    recommendation: BidRecommendation | None = None
    extraction: TenderExtraction | None = None
    preference_estimate: dict | None = None


class PricingScenarioIn(BaseModel):
    """What-if pricing against an assumed competitor price."""

    our_price_cents: int = Field(gt=0)
    assumed_lowest_price_cents: int = Field(gt=0)
    estimated_value_cents: int | None = None
    system: str | None = Field(default=None, description="80/20 or 90/10; inferred when omitted")
    stated_goal_points: float | None = None


class ResponseSection(BaseModel):
    heading: str
    body: str = Field(description="Draft prose for this section, in the company's voice")
    evidence_needed: list[str] = Field(
        default_factory=list, description="Facts or documents the client must supply"
    )


class TenderResponseDraft(BaseModel):
    """A first draft of the narrative sections of a bid response."""

    executive_summary: str
    sections: list[ResponseSection]
    compliance_checklist: list[str]
    assumptions: list[str] = Field(
        default_factory=list,
        description="Everything assumed rather than known — the client must verify each one",
    )
