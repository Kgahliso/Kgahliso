"""Tender agent — orchestration.

Deterministic scoring runs first and is authoritative. The model then explains
the result and drafts prose. It never overturns a disqualifier.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.agents.tender import prompts, scoring
from app.agents.tender.schemas import (
    BidRecommendation,
    PricingScenarioIn,
    TenderAssessmentOut,
    TenderExtraction,
    TenderIn,
    TenderResponseDraft,
)
from app.deps import TenantContext
from app.llm import LLMClient
from app.models import BidDecision, Tender, TenderAssessment

# A fit score at or above this bids automatically; below the lower bound it is a
# no-bid. Between the two a human decides. Tunable per tenant.
BID_THRESHOLD = 70
NO_BID_THRESHOLD = 40


class TenderAgent:
    def __init__(self, ctx: TenantContext, llm: LLMClient) -> None:
        self.ctx = ctx
        self.db: Session = ctx.db
        self.llm = llm

    # ── ingestion ──────────────────────────────────────────────────────────

    def ingest(self, payload: TenderIn) -> Tender:
        """Upsert a tender. Idempotent on (tenant, source, reference).

        The scraper re-runs hourly and re-sends everything it can see, so this
        has to be safe to call repeatedly with the same advert.
        """
        tender = self.db.execute(
            select(Tender).where(
                Tender.tenant_id == self.ctx.id,
                Tender.source == payload.source,
                Tender.reference == payload.reference,
            )
        ).scalar_one_or_none()

        if tender is None:
            tender = Tender(tenant_id=self.ctx.id, **payload.model_dump())
            self.db.add(tender)
            self.db.flush()
            audit.record(
                self.db,
                tenant_id=self.ctx.id,
                agent="tender",
                action="tender.ingested",
                subject_ref=payload.reference,
                detail={"source": payload.source, "title": payload.title[:200]},
            )
            return tender

        # Re-scrapes may correct a closing date or add a briefing. Take the new
        # values but never overwrite something we have with a null.
        for field, value in payload.model_dump().items():
            if value not in (None, {}, []):
                setattr(tender, field, value)
        self.db.flush()
        return tender

    # ── assessment ─────────────────────────────────────────────────────────

    def _company_profile(self) -> dict:
        tenant = self.ctx.tenant
        profile = dict(tenant.profile or {})
        profile.setdefault("cidb_grading", tenant.cidb_grading)
        profile.setdefault("bbbee_level", tenant.bbbee_level)
        profile.setdefault("csd_supplier_number", tenant.csd_supplier_number)
        profile.setdefault("registration_number", tenant.registration_number)
        profile.setdefault("industry", tenant.industry)
        return profile

    def _fit_input(self, tender: Tender, extraction: TenderExtraction | None) -> scoring.FitInput:
        profile = self._company_profile()
        required_cidb = tender.required_cidb_grading or (
            extraction.required_cidb_grading if extraction else None
        )
        return scoring.FitInput(
            tender_category=tender.category or tender.title,
            tender_province=tender.province,
            tender_value_cents=tender.estimated_value_cents,
            closing_at=tender.closing_at,
            briefing_at=tender.briefing_at,
            briefing_compulsory=tender.briefing_compulsory,
            required_cidb=required_cidb,
            company_categories=profile.get("categories", []),
            company_provinces=profile.get("provinces", []),
            company_cidb=profile.get("cidb_grading"),
            max_contract_value_cents=profile.get("max_contract_value_cents"),
            min_contract_value_cents=profile.get("min_contract_value_cents"),
            past_wins_in_category=self._past_wins(tender),
            csd_registered=bool(profile.get("csd_supplier_number")),
            tax_compliant=bool(profile.get("tax_compliant")),
        )

    def _past_wins(self, tender: Tender) -> int:
        """Count past projects whose category overlaps this tender's."""
        projects = (self.ctx.tenant.profile or {}).get("past_projects", [])
        target = scoring._tokens(tender.category or tender.title)
        if not target:
            return 0
        return sum(
            1
            for p in projects
            if scoring._tokens(f"{p.get('category', '')} {p.get('title', '')}") & target
        )

    def extract(self, tender: Tender, document_text: str) -> TenderExtraction:
        """Pull structured facts out of the bid advert or document text."""
        result = self.llm.structured(
            agent_instructions=prompts.EXTRACTION_INSTRUCTIONS,
            tenant_context=prompts.build_company_context(
                company_name=self.ctx.tenant.name,
                profile=self._company_profile(),
                past_projects=(self.ctx.tenant.profile or {}).get("past_projects", []),
            ),
            user_content=(
                f"Tender reference: {tender.reference}\n"
                f"Title: {tender.title}\n"
                f"Buyer: {tender.buyer or 'not stated'}\n\n"
                f"Document text:\n{document_text}"
            ),
            output_model=TenderExtraction,
            max_tokens=4000,
        )
        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="tender",
            action="tender.extracted",
            subject_ref=tender.reference,
            detail={"confidence": result.output.extraction_confidence},
            usage=result.usage,
        )
        return result.output

    def assess(
        self, tender: Tender, *, document_text: str | None = None, now: datetime | None = None
    ) -> TenderAssessmentOut:
        now = now or datetime.now(UTC)
        extraction = self.extract(tender, document_text) if document_text else None

        fit = scoring.score_fit(self._fit_input(tender, extraction), now=now)

        # The deterministic layer owns the decision boundary. The model is only
        # asked to explain and frame it.
        if fit.disqualifiers:
            decision = BidDecision.NO_BID
        elif fit.score >= BID_THRESHOLD:
            decision = BidDecision.BID
        elif fit.score < NO_BID_THRESHOLD:
            decision = BidDecision.NO_BID
        else:
            decision = BidDecision.REVIEW

        docs = scoring.required_documents(
            is_construction=bool(
                extraction.is_construction if extraction else tender.required_cidb_grading
            ),
            has_local_content=bool(
                extraction.has_local_content_requirement if extraction else False
            ),
        )

        recommendation = self._recommend(tender, fit, decision, extraction)

        preference = None
        if tender.estimated_value_cents:
            system = scoring.choose_preference_system(tender.estimated_value_cents)
            preference = {
                "system": system,
                "note": (
                    "Points depend on the lowest acceptable tender, which is unknown until "
                    "opening. Use the pricing scenario endpoint to model it."
                ),
            }

        row = self._persist(tender, fit, decision, docs, recommendation)

        return TenderAssessmentOut(
            tender_id=tender.id,
            reference=tender.reference,
            title=tender.title,
            closing_at=tender.closing_at,
            fit_score=row.fit_score,
            decision=row.decision,
            disqualifiers=fit.disqualifiers,
            strengths=fit.strengths,
            gaps=fit.gaps,
            score_breakdown=fit.breakdown,
            required_documents=docs,
            recommendation=recommendation,
            extraction=extraction,
            preference_estimate=preference,
        )

    def _recommend(
        self,
        tender: Tender,
        fit: scoring.FitResult,
        decision: BidDecision,
        extraction: TenderExtraction | None,
    ) -> BidRecommendation:
        facts = [
            f"Tender: {tender.reference} — {tender.title}",
            f"Buyer: {tender.buyer or 'not stated'}",
            f"Province: {tender.province or 'not stated'}",
            f"Closing: {tender.closing_at.isoformat() if tender.closing_at else 'not stated'}",
            "Estimated value: "
            + (
                f"R{tender.estimated_value_cents / 100:,.0f}"
                if tender.estimated_value_cents
                else "not published"
            ),
            "",
            f"Computed fit score: {fit.score}/100  (breakdown: {fit.breakdown})",
            f"Decision from the scoring rules: {decision.value}",
            f"Disqualifiers: {fit.disqualifiers or 'none'}",
            f"Strengths: {fit.strengths or 'none identified'}",
            f"Gaps: {fit.gaps or 'none identified'}",
            f"CIDB check: {fit.cidb.reason}",
        ]
        if extraction:
            facts += [
                "",
                f"From the bid document (confidence {extraction.extraction_confidence}):",
                f"Summary: {extraction.summary}",
                f"Scope: {'; '.join(extraction.scope_items) or 'not itemised'}",
                "Functionality criteria: "
                f"{'; '.join(extraction.functionality_criteria) or 'none stated'}",
                f"Red flags: {'; '.join(extraction.red_flags) or 'none'}",
            ]
        facts.append("\nWrite the recommendation.")

        result = self.llm.structured(
            agent_instructions=prompts.RECOMMENDATION_INSTRUCTIONS,
            tenant_context=prompts.build_company_context(
                company_name=self.ctx.tenant.name,
                profile=self._company_profile(),
                past_projects=(self.ctx.tenant.profile or {}).get("past_projects", []),
            ),
            user_content="\n".join(facts),
            output_model=BidRecommendation,
            max_tokens=2000,
        )

        recommendation = result.output
        # The model advises; the rules decide. If it disagrees with a
        # disqualifier we keep the rule and keep its reasoning as commentary.
        if fit.disqualifiers and recommendation.decision != BidDecision.NO_BID:
            audit.record(
                self.db,
                tenant_id=self.ctx.id,
                agent="tender",
                action="recommendation.overridden",
                subject_ref=tender.reference,
                outcome="corrected",
                detail={
                    "model_decision": recommendation.decision.value,
                    "enforced": "no_bid",
                    "disqualifiers": fit.disqualifiers,
                },
            )
            recommendation = recommendation.model_copy(update={"decision": BidDecision.NO_BID})

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="tender",
            action="tender.assessed",
            subject_ref=tender.reference,
            detail={"fit_score": fit.score, "decision": decision.value},
            usage=result.usage,
        )
        return recommendation

    def _persist(
        self,
        tender: Tender,
        fit: scoring.FitResult,
        decision: BidDecision,
        docs: list[dict],
        recommendation: BidRecommendation,
    ) -> TenderAssessment:
        row = self.db.execute(
            select(TenderAssessment).where(TenderAssessment.tender_id == tender.id)
        ).scalar_one_or_none()
        if row is None:
            row = TenderAssessment(tenant_id=self.ctx.id, tender_id=tender.id)
            self.db.add(row)

        row.fit_score = fit.score
        row.decision = decision
        row.disqualifiers = fit.disqualifiers
        row.strengths = fit.strengths
        row.gaps = fit.gaps
        row.required_documents = docs
        row.rationale = recommendation.rationale
        self.db.flush()
        return row

    # ── pricing ────────────────────────────────────────────────────────────

    def price_scenario(self, payload: PricingScenarioIn) -> dict:
        """Model preference points at a candidate price."""
        estimate = scoring.estimate_preference_points(
            our_price_cents=payload.our_price_cents,
            assumed_lowest_price_cents=payload.assumed_lowest_price_cents,
            estimated_value_cents=payload.estimated_value_cents,
            system=payload.system,
            stated_goal_points=payload.stated_goal_points,
            bbbee_level=self.ctx.tenant.bbbee_level,
        )
        return {
            "system": estimate.system,
            "price_points": float(estimate.price_points),
            "specific_goal_points": float(estimate.specific_goal_points),
            "total_points": float(estimate.total),
            "goal_points_are_estimated": estimate.goal_points_are_estimated,
            "basis": estimate.basis,
            "caveat": (
                "The lowest acceptable tender price is only known at opening. "
                "This models one scenario, it does not predict the award."
            ),
        }

    # ── response drafting ──────────────────────────────────────────────────

    def draft_response(
        self, tender_id: uuid.UUID, *, required_sections: list[str], document_text: str | None
    ) -> TenderResponseDraft:
        tender = self.db.execute(
            select(Tender).where(Tender.id == tender_id, Tender.tenant_id == self.ctx.id)
        ).scalar_one()

        content = [
            f"Tender: {tender.reference} — {tender.title}",
            f"Buyer: {tender.buyer or 'not stated'}",
            f"Scope category: {tender.category or 'not stated'}",
            "",
            "Sections the buyer requires, in their order:",
            *(f"- {s}" for s in required_sections),
        ]
        if document_text:
            content += ["", "Relevant bid document text:", document_text]
        content.append("\nDraft the response.")

        result = self.llm.structured(
            agent_instructions=prompts.RESPONSE_DRAFT_INSTRUCTIONS,
            tenant_context=prompts.build_company_context(
                company_name=self.ctx.tenant.name,
                profile=self._company_profile(),
                past_projects=(self.ctx.tenant.profile or {}).get("past_projects", []),
            ),
            user_content="\n".join(content),
            output_model=TenderResponseDraft,
            max_tokens=16000,
        )
        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="tender",
            action="response.drafted",
            subject_ref=tender.reference,
            detail={"sections": len(result.output.sections)},
            usage=result.usage,
        )
        return result.output
