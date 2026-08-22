"""Debtor ageing, prioritisation and dunning rules.

None of this uses a model. Which invoice to chase, how hard, and whether we are
allowed to chase it at all are decisions a client must be able to audit line by
line — and get identical answers for on every run.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import date, timedelta

# South African debt prescribes three years after it becomes due
# (Prescription Act 68 of 1969, s11(d)), unless interrupted by acknowledgement
# of the debt or service of process. We warn well before the cliff because a
# prescribed debt is simply gone.
PRESCRIPTION_YEARS = 3
PRESCRIPTION_WARNING_DAYS = 180

AGEING_BUCKETS = ("current", "1-30", "31-60", "61-90", "90+")


class DunningStage(int, enum.Enum):
    """Escalation ladder. Each step is a distinct tone and a distinct channel."""

    PRE_DUE = 0        # courtesy reminder before the due date
    DUE = 1            # due today
    GENTLE = 2         # ~7 days overdue
    FIRM = 3           # ~14 days overdue
    FINAL = 4          # ~30 days overdue, final notice before escalation
    HANDOVER = 5       # legal letter of demand / collections handover — human only


STAGE_THRESHOLD_DAYS = {
    DunningStage.PRE_DUE: -3,
    DunningStage.DUE: 0,
    DunningStage.GENTLE: 7,
    DunningStage.FIRM: 14,
    DunningStage.FINAL: 30,
    DunningStage.HANDOVER: 60,
}

STAGE_TONE = {
    DunningStage.PRE_DUE: "friendly reminder",
    DunningStage.DUE: "friendly",
    DunningStage.GENTLE: "polite but direct",
    DunningStage.FIRM: "firm and businesslike",
    DunningStage.FINAL: "formal, final notice before escalation",
    DunningStage.HANDOVER: "formal legal escalation — drafted for a human to send",
}

# Never chase the same invoice twice inside this window, whatever the ladder says.
MIN_DAYS_BETWEEN_CONTACT = 5


def days_overdue(due_date: date, as_of: date) -> int:
    """Positive when overdue, negative when not yet due."""
    return (as_of - due_date).days


def ageing_bucket(due_date: date, as_of: date) -> str:
    d = days_overdue(due_date, as_of)
    if d <= 0:
        return "current"
    if d <= 30:
        return "1-30"
    if d <= 60:
        return "31-60"
    if d <= 90:
        return "61-90"
    return "90+"


def stage_for(due_date: date, as_of: date) -> DunningStage:
    """The stage this invoice has reached on the ladder."""
    d = days_overdue(due_date, as_of)
    reached = DunningStage.PRE_DUE
    for stage, threshold in STAGE_THRESHOLD_DAYS.items():
        if d >= threshold:
            reached = stage
    return reached


def prescription_date(due_date: date) -> date:
    """When this debt prescribes, absent interruption."""
    try:
        return due_date.replace(year=due_date.year + PRESCRIPTION_YEARS)
    except ValueError:  # 29 February
        return due_date.replace(year=due_date.year + PRESCRIPTION_YEARS, day=28)


def prescription_warning(due_date: date, as_of: date) -> str | None:
    prescribes = prescription_date(due_date)
    if as_of >= prescribes:
        return (
            f"This debt appears to have prescribed on {prescribes.isoformat()} "
            "under the Prescription Act. Take legal advice before pursuing it."
        )
    if (prescribes - as_of).days <= PRESCRIPTION_WARNING_DAYS:
        return (
            f"Prescribes on {prescribes.isoformat()} ({(prescribes - as_of).days} days). "
            "An acknowledgement of debt or summons interrupts prescription."
        )
    return None


# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class InvoiceView:
    """Flat projection of an invoice for the prioritisation pass."""

    invoice_id: str
    number: str
    customer_name: str
    amount_due_cents: int
    due_date: date
    status: str
    disputed: bool = False
    last_contacted: date | None = None
    collection_stage: int = 0
    open_promise_date: date | None = None
    contact_opted_out: bool = False
    customer_total_exposure_cents: int | None = None


@dataclass
class CollectionCandidate:
    invoice_id: str
    number: str
    customer_name: str
    amount_due_cents: int
    days_overdue: int
    bucket: str
    stage: DunningStage
    tone: str
    priority: int
    reasons: list[str] = field(default_factory=list)
    prescription_note: str | None = None
    requires_human: bool = False


@dataclass
class Suppressed:
    invoice_id: str
    number: str
    reason: str


def priority_score(invoice: InvoiceView, as_of: date) -> int:
    """0-100. Big, old, and not yet chased ranks highest.

    Deliberately biased towards *recoverable* money rather than simply the
    oldest debt: a 400-day invoice from a customer who has gone quiet is worth
    less attention than a 45-day invoice from a customer still trading.
    """
    d = days_overdue(invoice.due_date, as_of)
    if d <= 0:
        return 0

    # Value: log-ish banding so one huge invoice does not crowd out everything.
    rands = invoice.amount_due_cents / 100
    if rands >= 500_000:
        value_score = 40
    elif rands >= 100_000:
        value_score = 34
    elif rands >= 50_000:
        value_score = 28
    elif rands >= 10_000:
        value_score = 20
    elif rands >= 2_000:
        value_score = 12
    else:
        value_score = 6

    # Age: rises to a peak around 60-90 days then falls away, because recovery
    # odds drop sharply after that and effort is better spent elsewhere.
    if d <= 7:
        age_score = 8
    elif d <= 30:
        age_score = 22
    elif d <= 60:
        age_score = 32
    elif d <= 90:
        age_score = 35
    elif d <= 180:
        age_score = 26
    elif d <= 365:
        age_score = 16
    else:
        age_score = 8

    # Silence: the longer since we last said anything, the more due a touch is.
    if invoice.last_contacted is None:
        contact_score = 20
    else:
        since = (as_of - invoice.last_contacted).days
        contact_score = min(20, max(0, since - MIN_DAYS_BETWEEN_CONTACT) * 2)

    # Concentration: a customer who owes a lot in total is a bigger risk than
    # this one invoice suggests.
    exposure = invoice.customer_total_exposure_cents or invoice.amount_due_cents
    concentration_score = 5 if exposure >= 2 * invoice.amount_due_cents else 0

    return min(100, value_score + age_score + contact_score + concentration_score)


def build_worklist(
    invoices: list[InvoiceView], as_of: date
) -> tuple[list[CollectionCandidate], list[Suppressed]]:
    """Split open invoices into "chase today" and "do not chase, because".

    The suppression list is as much of a deliverable as the worklist. A client
    needs to see that the disputed invoice was skipped on purpose.
    """
    candidates: list[CollectionCandidate] = []
    suppressed: list[Suppressed] = []

    for inv in invoices:
        if inv.status in {"paid", "written_off", "draft"}:
            suppressed.append(Suppressed(inv.invoice_id, inv.number, f"invoice is {inv.status}"))
            continue
        if inv.amount_due_cents <= 0:
            suppressed.append(Suppressed(inv.invoice_id, inv.number, "nothing outstanding"))
            continue
        if inv.disputed or inv.status == "disputed":
            suppressed.append(
                Suppressed(
                    inv.invoice_id,
                    inv.number,
                    "invoice is disputed — chasing a disputed invoice damages the relationship "
                    "and weakens the client's position; resolve the dispute first",
                )
            )
            continue
        if inv.contact_opted_out:
            suppressed.append(
                Suppressed(inv.invoice_id, inv.number, "contact has opted out of messaging")
            )
            continue
        if inv.open_promise_date is not None and inv.open_promise_date >= as_of:
            suppressed.append(
                Suppressed(
                    inv.invoice_id,
                    inv.number,
                    f"customer promised payment by {inv.open_promise_date.isoformat()}",
                )
            )
            continue

        d = days_overdue(inv.due_date, as_of)
        if d < STAGE_THRESHOLD_DAYS[DunningStage.PRE_DUE]:
            suppressed.append(Suppressed(inv.invoice_id, inv.number, "not due yet"))
            continue

        if (
            inv.last_contacted is not None
            and (as_of - inv.last_contacted).days < MIN_DAYS_BETWEEN_CONTACT
        ):
            suppressed.append(
                Suppressed(
                    inv.invoice_id,
                    inv.number,
                    f"contacted {(as_of - inv.last_contacted).days} day(s) ago — "
                    f"minimum gap is {MIN_DAYS_BETWEEN_CONTACT} days",
                )
            )
            continue

        stage = stage_for(inv.due_date, as_of)
        # Never repeat a stage we have already sent; move up or wait.
        if stage.value <= inv.collection_stage and inv.collection_stage > 0:
            suppressed.append(
                Suppressed(
                    inv.invoice_id,
                    inv.number,
                    f"stage {stage.name} already sent — waiting for the next escalation step",
                )
            )
            continue

        reasons = [f"{d} days overdue", f"R{inv.amount_due_cents / 100:,.2f} outstanding"]
        if inv.last_contacted is None:
            reasons.append("never contacted about this invoice")

        candidates.append(
            CollectionCandidate(
                invoice_id=inv.invoice_id,
                number=inv.number,
                customer_name=inv.customer_name,
                amount_due_cents=inv.amount_due_cents,
                days_overdue=d,
                bucket=ageing_bucket(inv.due_date, as_of),
                stage=stage,
                tone=STAGE_TONE[stage],
                priority=priority_score(inv, as_of),
                reasons=reasons,
                prescription_note=prescription_warning(inv.due_date, as_of),
                # The final notice and anything beyond it carries legal weight.
                # A machine does not send those unreviewed.
                requires_human=stage.value >= DunningStage.FINAL.value,
            )
        )

    candidates.sort(key=lambda c: (-c.priority, -c.days_overdue))
    return candidates, suppressed


def ageing_summary(invoices: list[InvoiceView], as_of: date) -> dict[str, int]:
    """Total outstanding cents per ageing bucket."""
    totals = dict.fromkeys(AGEING_BUCKETS, 0)
    for inv in invoices:
        if inv.status in {"paid", "written_off", "draft"} or inv.amount_due_cents <= 0:
            continue
        totals[ageing_bucket(inv.due_date, as_of)] += inv.amount_due_cents
    return totals


def days_sales_outstanding(
    receivables_cents: int, credit_sales_cents: int, period_days: int
) -> float:
    """DSO = receivables / credit sales * days in period.

    Returns 0.0 when there were no credit sales — an undefined ratio reported as
    a number would be read as "we collect instantly", which is the opposite of
    the truth.
    """
    if credit_sales_cents <= 0:
        return 0.0
    return round(receivables_cents / credit_sales_cents * period_days, 1)
