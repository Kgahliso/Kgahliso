"""KPI computation for the Executive Business Intelligence agent.

Reads across the other four agents' tables. Every number here is computed in
SQL or Python and handed to the model as fact — the model narrates, it never
calculates. If an owner is going to make a decision on a number, that number has
to be reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.collections import ageing
from app.models import (
    BidDecision,
    Conversation,
    Invoice,
    InvoiceStatus,
    Lead,
    LeadStage,
    ObligationInstance,
    ObligationStatus,
    Tender,
    TenderAssessment,
)

# A movement smaller than this is noise at SME scale and is not worth a mention.
MATERIAL_CHANGE_PCT = 10.0


@dataclass
class Metric:
    key: str
    label: str
    value: float
    unit: str  # zar_cents | count | days | percent | ratio
    prior: float | None = None
    direction_good: str = "up"  # up | down | neutral

    @property
    def change_pct(self) -> float | None:
        if self.prior is None or self.prior == 0:
            return None
        return round((self.value - self.prior) / abs(self.prior) * 100, 1)

    @property
    def is_material(self) -> bool:
        change = self.change_pct
        return change is not None and abs(change) >= MATERIAL_CHANGE_PCT

    @property
    def is_adverse(self) -> bool:
        change = self.change_pct
        if change is None or not self.is_material or self.direction_good == "neutral":
            return False
        return change < 0 if self.direction_good == "up" else change > 0

    def display(self) -> str:
        if self.unit == "zar_cents":
            rendered = f"R{self.value / 100:,.2f}"
        elif self.unit == "percent":
            rendered = f"{self.value:.1f}%"
        elif self.unit == "days":
            rendered = f"{self.value:.1f} days"
        elif self.unit == "count":
            rendered = f"{int(self.value):,}"
        else:
            rendered = f"{self.value:,.2f}"

        change = self.change_pct
        if change is None:
            return f"{self.label}: {rendered}"
        arrow = "+" if change >= 0 else ""
        flag = "  <-- adverse" if self.is_adverse else ""
        return f"{self.label}: {rendered} ({arrow}{change}% vs prior period){flag}"


@dataclass
class Alert:
    severity: str  # critical | warning | info
    title: str
    detail: str
    source_agent: str


class KpiEngine:
    def __init__(self, db: Session, tenant_id, subscribed: set[str]) -> None:
        self.db = db
        self.tenant_id = tenant_id
        # Only report on agents the client actually pays for. A dashboard full
        # of empty panels for unsold agents reads as a broken product.
        self.subscribed = subscribed

    # ── period helpers ─────────────────────────────────────────────────────

    @staticmethod
    def periods(as_of: date, days: int) -> tuple[tuple[date, date], tuple[date, date]]:
        current = (as_of - timedelta(days=days - 1), as_of)
        prior_end = current[0] - timedelta(days=1)
        prior = (prior_end - timedelta(days=days - 1), prior_end)
        return current, prior

    # ── metric families ────────────────────────────────────────────────────

    def _invoiced(self, window: tuple[date, date]) -> int:
        return int(
            self.db.execute(
                select(func.coalesce(func.sum(Invoice.total_cents), 0)).where(
                    Invoice.tenant_id == self.tenant_id,
                    Invoice.issue_date >= window[0],
                    Invoice.issue_date <= window[1],
                    Invoice.status != InvoiceStatus.DRAFT,
                )
            ).scalar_one()
        )

    def finance_metrics(self, current: tuple[date, date], prior: tuple[date, date]) -> list[Metric]:
        if "collections" not in self.subscribed:
            return []

        invoiced = self._invoiced(current)
        invoiced_prior = self._invoiced(prior)

        open_invoices = (
            self.db.execute(
                select(Invoice).where(
                    Invoice.tenant_id == self.tenant_id,
                    Invoice.status.notin_([InvoiceStatus.PAID, InvoiceStatus.WRITTEN_OFF]),
                )
            )
            .scalars()
            .all()
        )

        receivables = sum(i.amount_due_cents for i in open_invoices)
        overdue = sum(i.amount_due_cents for i in open_invoices if i.due_date < current[1])
        period_days = (current[1] - current[0]).days + 1
        dso = ageing.days_sales_outstanding(receivables, invoiced, period_days)

        overdue_pct = round(overdue / receivables * 100, 1) if receivables else 0.0

        # Concentration: the biggest single debtor as a share of the book.
        by_customer: dict[str, int] = {}
        for i in open_invoices:
            by_customer[i.customer_name] = by_customer.get(i.customer_name, 0) + i.amount_due_cents
        top_share = (
            round(max(by_customer.values()) / receivables * 100, 1)
            if receivables and by_customer
            else 0.0
        )

        return [
            Metric("invoiced", "Invoiced", invoiced, "zar_cents", invoiced_prior, "up"),
            Metric(
                "receivables", "Outstanding receivables", receivables, "zar_cents", None, "down"
            ),
            Metric("overdue_value", "Overdue receivables", overdue, "zar_cents", None, "down"),
            Metric(
                "overdue_pct", "Overdue share of the book", overdue_pct, "percent", None, "down"
            ),
            Metric("dso", "Days sales outstanding", dso, "days", None, "down"),
            Metric(
                "debtor_concentration",
                "Largest debtor as a share of the book",
                top_share,
                "percent",
                None,
                "down",
            ),
        ]

    def sales_metrics(self, current: tuple[date, date], prior: tuple[date, date]) -> list[Metric]:
        if "sales" not in self.subscribed:
            return []

        def leads_in(window: tuple[date, date], stage: LeadStage | None = None) -> int:
            stmt = select(func.count(Lead.id)).where(
                Lead.tenant_id == self.tenant_id,
                func.date(Lead.created_at) >= window[0],
                func.date(Lead.created_at) <= window[1],
            )
            if stage is not None:
                stmt = stmt.where(Lead.stage == stage)
            return int(self.db.execute(stmt).scalar_one())

        new_leads = leads_in(current)
        new_leads_prior = leads_in(prior)
        won = leads_in(current, LeadStage.WON)

        qualified = int(
            self.db.execute(
                select(func.count(Lead.id)).where(
                    Lead.tenant_id == self.tenant_id,
                    Lead.stage.in_([LeadStage.QUALIFIED, LeadStage.QUOTED]),
                )
            ).scalar_one()
        )

        conversations = int(
            self.db.execute(
                select(func.count(Conversation.id)).where(
                    Conversation.tenant_id == self.tenant_id,
                    func.date(Conversation.created_at) >= current[0],
                    func.date(Conversation.created_at) <= current[1],
                )
            ).scalar_one()
        )

        escalated = int(
            self.db.execute(
                select(func.count(Conversation.id)).where(
                    Conversation.tenant_id == self.tenant_id,
                    Conversation.escalated_at.is_not(None),
                    func.date(Conversation.created_at) >= current[0],
                    func.date(Conversation.created_at) <= current[1],
                )
            ).scalar_one()
        )

        conversion = round(won / new_leads * 100, 1) if new_leads else 0.0
        containment = (
            round((conversations - escalated) / conversations * 100, 1) if conversations else 0.0
        )

        return [
            Metric("new_leads", "New leads", new_leads, "count", new_leads_prior, "up"),
            Metric("qualified_pipeline", "Qualified leads open", qualified, "count", None, "up"),
            Metric("conversations", "Conversations handled", conversations, "count", None, "up"),
            Metric("lead_conversion", "Lead conversion", conversion, "percent", None, "up"),
            Metric(
                "agent_containment",
                "Handled without a human",
                containment,
                "percent",
                None,
                "up",
            ),
        ]

    def tender_metrics(self, current: tuple[date, date], prior: tuple[date, date]) -> list[Metric]:
        if "tender" not in self.subscribed:
            return []

        open_bids = int(
            self.db.execute(
                select(func.count(Tender.id))
                .join(TenderAssessment, TenderAssessment.tender_id == Tender.id)
                .where(
                    Tender.tenant_id == self.tenant_id,
                    TenderAssessment.decision == BidDecision.BID,
                    Tender.closing_at.is_not(None),
                )
            ).scalar_one()
        )

        assessed = int(
            self.db.execute(
                select(func.count(TenderAssessment.id)).where(
                    TenderAssessment.tenant_id == self.tenant_id,
                    func.date(TenderAssessment.created_at) >= current[0],
                    func.date(TenderAssessment.created_at) <= current[1],
                )
            ).scalar_one()
        )

        recommended = int(
            self.db.execute(
                select(func.count(TenderAssessment.id)).where(
                    TenderAssessment.tenant_id == self.tenant_id,
                    TenderAssessment.decision == BidDecision.BID,
                    func.date(TenderAssessment.created_at) >= current[0],
                    func.date(TenderAssessment.created_at) <= current[1],
                )
            ).scalar_one()
        )

        return [
            Metric("tenders_assessed", "Tenders assessed", assessed, "count", None, "neutral"),
            Metric("tenders_worth_bidding", "Worth bidding", recommended, "count", None, "up"),
            Metric("open_bid_pipeline", "Open bid opportunities", open_bids, "count", None, "up"),
        ]

    # ── alerts ─────────────────────────────────────────────────────────────

    def alerts(self, metrics: list[Metric], as_of: date) -> list[Alert]:
        """Things that need a decision this week, not a chart."""
        out: list[Alert] = []
        by_key = {m.key: m for m in metrics}

        if "compliance" in self.subscribed:
            overdue = (
                self.db.execute(
                    select(ObligationInstance).where(
                        ObligationInstance.tenant_id == self.tenant_id,
                        ObligationInstance.status == ObligationStatus.OVERDUE,
                    )
                )
                .scalars()
                .all()
            )
            if overdue:
                codes = ", ".join(sorted({o.obligation_code for o in overdue}))
                out.append(
                    Alert(
                        severity="critical",
                        title=f"{len(overdue)} statutory submission(s) overdue",
                        detail=(
                            f"Overdue: {codes}. Beyond the penalties, outstanding returns break "
                            "Tax Compliance Status, which stops you bidding on tenders and can "
                            "hold up payment from government customers."
                        ),
                        source_agent="compliance",
                    )
                )

        concentration = by_key.get("debtor_concentration")
        if concentration and concentration.value >= 40:
            out.append(
                Alert(
                    severity="warning",
                    title="Debtor concentration risk",
                    detail=(
                        f"One customer accounts for {concentration.value}% of everything owed to "
                        "you. If they delay, the business feels it immediately."
                    ),
                    source_agent="collections",
                )
            )

        overdue_pct = by_key.get("overdue_pct")
        if overdue_pct and overdue_pct.value >= 50:
            out.append(
                Alert(
                    severity="critical",
                    title="Over half the debtors book is overdue",
                    detail=(
                        f"{overdue_pct.value}% of receivables are past their due date. "
                        "This is a collections problem, not a sales problem."
                    ),
                    source_agent="collections",
                )
            )

        if "tender" in self.subscribed:
            soon = self.db.execute(
                select(Tender, TenderAssessment)
                .join(TenderAssessment, TenderAssessment.tender_id == Tender.id)
                .where(
                    Tender.tenant_id == self.tenant_id,
                    TenderAssessment.decision == BidDecision.BID,
                    Tender.closing_at.is_not(None),
                )
            ).all()
            closing_this_week = [
                t for t, _ in soon if t.closing_at and 0 <= (t.closing_at.date() - as_of).days <= 7
            ]
            if closing_this_week:
                refs = ", ".join(t.reference for t in closing_this_week[:3])
                out.append(
                    Alert(
                        severity="warning",
                        title=f"{len(closing_this_week)} recommended tender(s) close within 7 days",
                        detail=f"Closing soon: {refs}. Bid packs need to be moving now.",
                        source_agent="tender",
                    )
                )

        for metric in metrics:
            if metric.is_adverse:
                out.append(
                    Alert(
                        severity="warning",
                        title=f"{metric.label} moved the wrong way",
                        detail=f"{metric.display()}",
                        source_agent="insights",
                    )
                )

        order = {"critical": 0, "warning": 1, "info": 2}
        out.sort(key=lambda a: order[a.severity])
        return out

    # ── assembly ───────────────────────────────────────────────────────────

    def collect(self, as_of: date, period_days: int) -> tuple[list[Metric], list[Alert]]:
        current, prior = self.periods(as_of, period_days)
        metrics = [
            *self.finance_metrics(current, prior),
            *self.sales_metrics(current, prior),
            *self.tender_metrics(current, prior),
        ]
        return metrics, self.alerts(metrics, as_of)
