"""SARS & Compliance agent — orchestration."""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.agents.compliance import deadlines, prompts
from app.agents.compliance.schemas import (
    CalendarOut,
    ComplianceBriefing,
    ComplianceProfileIn,
    ObligationOut,
    SubmissionIn,
)
from app.deps import TenantContext
from app.llm import LLMClient
from app.models import ObligationInstance, ObligationStatus

DISCLAIMER = (
    "This is an operational reminder based on the information Technocede holds for this "
    "business. It is not tax advice and does not replace your accountant or tax "
    "practitioner. Dates marked provisional are published annually by the authority and "
    "must be confirmed against the current official notice."
)

_STATUS_MAP = {
    "overdue": ObligationStatus.OVERDUE,
    "due_soon": ObligationStatus.DUE_SOON,
    "upcoming": ObligationStatus.UPCOMING,
}


class ComplianceAgent:
    def __init__(self, ctx: TenantContext, llm: LLMClient) -> None:
        self.ctx = ctx
        self.db: Session = ctx.db
        self.llm = llm

    # ── profile ────────────────────────────────────────────────────────────

    def _profile(self, override: ComplianceProfileIn | None = None) -> deadlines.ComplianceProfile:
        """Build the deadline profile from the tenant record, with an override hook."""
        tenant = self.ctx.tenant
        stored = (tenant.profile or {}).get("compliance", {})

        if override is not None:
            data = override.model_dump()
        else:
            data = {
                "financial_year_end_month": tenant.financial_year_end_month,
                "vat_registered": bool(tenant.vat_number) or stored.get("vat_registered", False),
                "vat_category": stored.get("vat_category", "B"),
                "has_employees": bool(tenant.paye_reference) or stored.get("has_employees", False),
                "provisional_taxpayer": stored.get("provisional_taxpayer", True),
                "incorporation_date": stored.get("incorporation_date"),
                "exclude_codes": stored.get("exclude_codes", []),
                "include_optional": stored.get("include_optional", False),
            }

        incorporation = data.get("incorporation_date")
        if isinstance(incorporation, str):
            incorporation = date.fromisoformat(incorporation)

        return deadlines.ComplianceProfile(
            financial_year_end_month=data["financial_year_end_month"],
            vat_registered=data["vat_registered"],
            vat_category=data["vat_category"],
            has_employees=data["has_employees"],
            provisional_taxpayer=data["provisional_taxpayer"],
            incorporation_date=incorporation,
            exclude_codes=set(data.get("exclude_codes") or []),
            include_optional=data.get("include_optional", False),
        )

    # ── calendar ───────────────────────────────────────────────────────────

    def calendar(
        self,
        *,
        as_of: date | None = None,
        horizon_days: int = 180,
        lookback_days: int = 90,
        override: ComplianceProfileIn | None = None,
    ) -> CalendarOut:
        as_of = as_of or date.today()
        obligations = deadlines.generate(
            self._profile(override),
            as_of=as_of,
            horizon_days=horizon_days,
            lookback_days=lookback_days,
        )
        submitted = self._submitted_keys()

        buckets: dict[str, list[ObligationOut]] = {
            "overdue": [],
            "due_soon": [],
            "upcoming": [],
        }
        for o in obligations:
            if (o.code, o.period_key) in submitted:
                continue  # already filed; the client does not need chasing
            buckets[o.status].append(
                ObligationOut(
                    code=o.code,
                    name=o.name,
                    authority=o.authority,
                    period_key=o.period_key,
                    period_start=o.period_start,
                    period_end=o.period_end,
                    due_date=o.due_date,
                    days_until_due=o.days_until_due,
                    status=o.status,
                    is_provisional_date=o.is_provisional_date,
                    provisional_note=o.provisional_note,
                    checklist=o.checklist,
                    penalty_note=o.penalty_note,
                    variant=o.variant,
                )
            )

        self._persist(obligations, submitted)

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="compliance",
            action="calendar.generated",
            detail={
                "as_of": as_of.isoformat(),
                "overdue": len(buckets["overdue"]),
                "due_soon": len(buckets["due_soon"]),
                "upcoming": len(buckets["upcoming"]),
            },
        )

        return CalendarOut(as_of=as_of, disclaimer=DISCLAIMER, **buckets)

    def _submitted_keys(self) -> set[tuple[str, str]]:
        rows = self.db.execute(
            select(ObligationInstance.obligation_code, ObligationInstance.period_key).where(
                ObligationInstance.tenant_id == self.ctx.id,
                ObligationInstance.status.in_(
                    [ObligationStatus.SUBMITTED, ObligationStatus.NOT_APPLICABLE]
                ),
            )
        ).all()
        return {(code, period) for code, period in rows}

    def _persist(
        self, obligations: list[deadlines.Obligation], submitted: set[tuple[str, str]]
    ) -> None:
        """Materialise instances so reminders and dashboards have stable rows."""
        existing = {
            (row.obligation_code, row.period_key): row
            for row in self.db.execute(
                select(ObligationInstance).where(ObligationInstance.tenant_id == self.ctx.id)
            ).scalars()
        }

        for o in obligations:
            key = (o.code, o.period_key)
            if key in submitted:
                continue
            row = existing.get(key)
            if row is None:
                row = ObligationInstance(
                    tenant_id=self.ctx.id,
                    obligation_code=o.code,
                    authority=o.authority,
                    period_key=o.period_key,
                )
                self.db.add(row)
            row.period_start = o.period_start
            row.period_end = o.period_end
            row.due_date = o.due_date
            row.status = _STATUS_MAP[o.status]
            row.checklist = o.checklist
        self.db.flush()

    # ── briefing ───────────────────────────────────────────────────────────

    def briefing(self, calendar: CalendarOut) -> ComplianceBriefing:
        """Turn the calendar into something an owner will actually read."""

        def render(items: list[ObligationOut]) -> list[str]:
            out = []
            for o in items:
                line = (
                    f"- {o.name} ({o.code}), period {o.period_key}, "
                    f"due {o.due_date.isoformat()} "
                    f"({abs(o.days_until_due)} days "
                    f"{'overdue' if o.days_until_due < 0 else 'away'})"
                )
                if o.is_provisional_date:
                    line += " [PROVISIONAL DATE — must be confirmed]"
                if o.penalty_note:
                    line += f"\n    consequence of missing it: {o.penalty_note.strip()}"
                out.append(line)
            return out

        sections = [f"Today's date: {calendar.as_of.isoformat()}"]
        if calendar.overdue:
            sections += ["", "OVERDUE:", *render(calendar.overdue)]
        if calendar.due_soon:
            sections += ["", "DUE SOON:", *render(calendar.due_soon)]
        if calendar.upcoming:
            sections += ["", "UPCOMING:", *render(calendar.upcoming[:6])]
        if not (calendar.overdue or calendar.due_soon or calendar.upcoming):
            sections += ["", "Nothing falls due in the period covered."]
        sections.append("\nWrite the briefing.")

        result = self.llm.structured(
            agent_instructions=prompts.BRIEFING_INSTRUCTIONS,
            tenant_context=prompts.build_compliance_context(
                business_name=self.ctx.tenant.name,
                profile={
                    "registration_number": self.ctx.tenant.registration_number,
                    "vat_number": self.ctx.tenant.vat_number,
                    "paye_reference": self.ctx.tenant.paye_reference,
                    "industry": self.ctx.tenant.industry,
                    **(self.ctx.tenant.profile or {}).get("compliance", {}),
                },
            ),
            user_content="\n".join(sections),
            output_model=ComplianceBriefing,
            max_tokens=2000,
        )

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="compliance",
            action="briefing.generated",
            detail={"overdue": len(calendar.overdue), "due_soon": len(calendar.due_soon)},
            usage=result.usage,
        )
        return result.output

    # ── submissions ────────────────────────────────────────────────────────

    def mark_submitted(self, payload: SubmissionIn) -> dict:
        """Record a filing so the client stops being reminded about it."""
        row = self.db.execute(
            select(ObligationInstance).where(
                ObligationInstance.tenant_id == self.ctx.id,
                ObligationInstance.obligation_code == payload.obligation_code,
                ObligationInstance.period_key == payload.period_key,
            )
        ).scalar_one_or_none()

        if row is None:
            raise ValueError(
                f"no obligation instance for {payload.obligation_code} / {payload.period_key}"
            )

        row.status = ObligationStatus.SUBMITTED
        row.submitted_at = datetime.combine(
            payload.submitted_on or date.today(), datetime.min.time(), tzinfo=UTC
        )
        row.reference = payload.reference
        row.amount_cents = payload.amount_cents
        row.notes = payload.notes
        self.db.flush()

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="compliance",
            action="obligation.submitted",
            subject_ref=f"{payload.obligation_code}/{payload.period_key}",
            actor="client",
            detail={"reference": payload.reference},
        )
        return {
            "obligation": payload.obligation_code,
            "period": payload.period_key,
            "status": row.status.value,
        }

    def due_for_reminder(self, as_of: date | None = None) -> list[dict]:
        """Obligations whose reminder cadence says nudge today.

        Runs off the persisted instances so a reminder is not re-sent when the
        calendar is regenerated twice in a day.
        """
        as_of = as_of or date.today()
        schedule = deadlines.load_rules()["reminder_schedule"]

        rows = (
            self.db.execute(
                select(ObligationInstance).where(
                    ObligationInstance.tenant_id == self.ctx.id,
                    ObligationInstance.status.notin_(
                        [ObligationStatus.SUBMITTED, ObligationStatus.NOT_APPLICABLE]
                    ),
                )
            )
            .scalars()
            .all()
        )

        out = []
        for row in rows:
            delta = (row.due_date - as_of).days
            offsets = (
                schedule["monthly"] if row.obligation_code == "EMP201" else schedule["default"]
            )
            if delta >= 0 and delta in offsets:
                out.append({"code": row.obligation_code, "period": row.period_key, "days": delta})
            elif delta < 0 and -delta in schedule["overdue_followup_days"]:
                out.append(
                    {"code": row.obligation_code, "period": row.period_key, "days_overdue": -delta}
                )
        return out
