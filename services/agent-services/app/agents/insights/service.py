"""Executive Business Intelligence agent — orchestration."""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.agents.insights import prompts
from app.agents.insights.kpis import Alert, KpiEngine, Metric
from app.agents.insights.schemas import (
    AlertOut,
    AskOut,
    BriefNarrative,
    ExecutiveBriefOut,
    MetricOut,
)
from app.deps import TenantContext
from app.llm import LLMClient
from app.models import AgentSubscription, ExecutiveBrief, KpiSnapshot, SubscriptionStatus

AGENT_LABELS = {
    "sales": "Sales & WhatsApp",
    "tender": "Tender Intelligence",
    "collections": "Finance & Collections",
    "compliance": "SARS & Compliance",
}


class InsightsAgent:
    def __init__(self, ctx: TenantContext, llm: LLMClient) -> None:
        self.ctx = ctx
        self.db: Session = ctx.db
        self.llm = llm

    def _subscribed(self) -> set[str]:
        rows = self.db.execute(
            select(AgentSubscription.agent).where(
                AgentSubscription.tenant_id == self.ctx.id,
                AgentSubscription.status.in_(
                    [SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIAL]
                ),
            )
        ).scalars()
        return {a.value for a in rows}

    def _engine(self) -> KpiEngine:
        return KpiEngine(self.db, self.ctx.id, self._subscribed())

    # ── brief ──────────────────────────────────────────────────────────────

    def brief(
        self, *, as_of: date | None = None, period_days: int = 7, persist: bool = True
    ) -> ExecutiveBriefOut:
        as_of = as_of or date.today()
        engine = self._engine()
        metrics, alerts = engine.collect(as_of, period_days)

        narrative = self._narrate(metrics, alerts, as_of, period_days)
        self._snapshot(metrics, as_of)

        subscribed = self._subscribed()
        contributing = sorted(AGENT_LABELS[a] for a in subscribed if a in AGENT_LABELS)
        missing = sorted(AGENT_LABELS[a] for a in AGENT_LABELS if a not in subscribed)
        coverage = "Covers: " + (", ".join(contributing) or "no data-producing agents yet")
        if missing:
            coverage += f". Not covered (agent not active): {', '.join(missing)}."

        out = ExecutiveBriefOut(
            as_of=as_of,
            period_days=period_days,
            headline=narrative.headline,
            narrative=narrative.narrative,
            actions=narrative.actions,
            watch_items=narrative.watch_items,
            good_news=narrative.good_news,
            metrics=[self._metric_out(m) for m in metrics],
            alerts=[
                AlertOut(
                    severity=a.severity,
                    title=a.title,
                    detail=a.detail,
                    source_agent=a.source_agent,
                )
                for a in alerts
            ],
            coverage_note=coverage,
        )

        if persist:
            self.db.add(
                ExecutiveBrief(
                    tenant_id=self.ctx.id,
                    period="weekly" if period_days <= 7 else "monthly",
                    as_of=as_of,
                    headline=out.headline,
                    narrative=out.narrative,
                    metrics={m.key: m.value for m in metrics},
                    alerts=[a.model_dump() for a in out.alerts],
                    actions=out.actions,
                )
            )
            self.db.flush()

        return out

    @staticmethod
    def _metric_out(m: Metric) -> MetricOut:
        return MetricOut(
            key=m.key,
            label=m.label,
            value=m.value,
            unit=m.unit,
            prior=m.prior,
            change_pct=m.change_pct,
            is_adverse=m.is_adverse,
            display=m.display(),
        )

    def _narrate(
        self, metrics: list[Metric], alerts: list[Alert], as_of: date, period_days: int
    ) -> BriefNarrative:
        lines = [
            f"Reporting date: {as_of.isoformat()}",
            f"Period: the last {period_days} days, compared with the {period_days} days before it.",
            "",
            "METRICS (these are facts — do not recompute or add to them):",
        ]
        lines += [f"- {m.display()}" for m in metrics] or ["(no metrics available yet)"]

        if alerts:
            lines += ["", "ALERTS ALREADY TRIGGERED BY RULES:"]
            lines += [f"- [{a.severity}] {a.title}: {a.detail}" for a in alerts]
        else:
            lines += ["", "No rule-based alerts fired this period."]

        lines.append("\nWrite the brief.")

        result = self.llm.structured(
            agent_instructions=prompts.BRIEF_INSTRUCTIONS,
            tenant_context=prompts.build_insights_context(
                business_name=self.ctx.tenant.name,
                profile={
                    "industry": self.ctx.tenant.industry,
                    **(self.ctx.tenant.profile or {}).get("insights", {}),
                },
            ),
            user_content="\n".join(lines),
            output_model=BriefNarrative,
            max_tokens=3000,
        )

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="insights",
            action="brief.generated",
            detail={"metrics": len(metrics), "alerts": len(alerts), "period_days": period_days},
            usage=result.usage,
        )
        return result.output

    def _snapshot(self, metrics: list[Metric], as_of: date) -> None:
        """Store the period's values so trends survive a data source going away."""
        existing = {
            (row.metric, row.as_of): row
            for row in self.db.execute(
                select(KpiSnapshot).where(
                    KpiSnapshot.tenant_id == self.ctx.id, KpiSnapshot.as_of == as_of
                )
            ).scalars()
        }
        for m in metrics:
            row = existing.get((m.key, as_of))
            if row is None:
                row = KpiSnapshot(
                    tenant_id=self.ctx.id, metric=m.key, as_of=as_of, unit=m.unit
                )
                self.db.add(row)
            row.value = m.value
            row.unit = m.unit
        self.db.flush()

    # ── ask ────────────────────────────────────────────────────────────────

    def ask(self, question: str, *, as_of: date | None = None, period_days: int = 30) -> AskOut:
        """Answer a question strictly from the tenant's own computed metrics."""
        as_of = as_of or date.today()
        metrics, alerts = self._engine().collect(as_of, period_days)

        lines = [
            f"Today: {as_of.isoformat()}",
            f"Metrics cover the last {period_days} days versus the prior {period_days} days.",
            "",
            "AVAILABLE METRICS:",
        ]
        lines += [f"- {m.key}: {m.display()}" for m in metrics] or ["(none)"]
        if alerts:
            lines += ["", "ACTIVE ALERTS:"] + [f"- {a.title}: {a.detail}" for a in alerts]
        lines += ["", f"The owner asks: {question}"]

        result = self.llm.structured(
            agent_instructions=prompts.ASK_INSTRUCTIONS,
            tenant_context=prompts.build_insights_context(
                business_name=self.ctx.tenant.name,
                profile={
                    "industry": self.ctx.tenant.industry,
                    **(self.ctx.tenant.profile or {}).get("insights", {}),
                },
            ),
            user_content="\n".join(lines),
            output_model=AskOut,
            max_tokens=1500,
            effort="medium",
        )

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="insights",
            action="question.answered",
            detail={"answerable": result.output.answerable, "metrics": result.output.metrics_used},
            usage=result.usage,
        )
        return result.output

    def mark_delivered(self, brief_id) -> dict:
        brief = self.db.execute(
            select(ExecutiveBrief).where(
                ExecutiveBrief.id == brief_id, ExecutiveBrief.tenant_id == self.ctx.id
            )
        ).scalar_one()
        brief.delivered_at = datetime.now(UTC)
        self.db.flush()
        return {"brief_id": str(brief.id), "delivered_at": brief.delivered_at.isoformat()}
