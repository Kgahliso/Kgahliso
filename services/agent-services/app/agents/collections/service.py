"""Finance & Collections agent — orchestration."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit
from app.agents.collections import ageing, prompts
from app.agents.collections.schemas import (
    DunningMessage,
    InvoiceIn,
    PaymentPromise,
    ReconciliationOut,
    SuppressedItem,
    SyncResult,
    WorklistItem,
    WorklistOut,
)
from app.agents.sales.service import normalise_msisdn
from app.deps import TenantContext
from app.llm import LLMClient
from app.models import (
    CollectionAction,
    ConsentBasis,
    Contact,
    Invoice,
    InvoiceStatus,
    PromiseToPay,
)
from app.redaction import redact_if_enabled


class CollectionsAgent:
    def __init__(self, ctx: TenantContext, llm: LLMClient) -> None:
        self.ctx = ctx
        self.db: Session = ctx.db
        self.llm = llm

    # ── sync ───────────────────────────────────────────────────────────────

    def sync_invoices(self, source: str, invoices: list[InvoiceIn]) -> SyncResult:
        """Upsert invoices from Xero / Sage / QuickBooks / a spreadsheet.

        We never delete. An invoice that disappears from the feed is left alone
        rather than assumed settled — a broken sync must not silently stop the
        client chasing real money.
        """
        existing = {
            row.external_id: row
            for row in self.db.execute(
                select(Invoice).where(Invoice.tenant_id == self.ctx.id, Invoice.source == source)
            ).scalars()
        }

        created = updated = closed = 0
        for payload in invoices:
            row = existing.get(payload.external_id)
            contact = self._link_contact(payload)

            if row is None:
                row = Invoice(
                    tenant_id=self.ctx.id,
                    source=source,
                    external_id=payload.external_id,
                    number=payload.number,
                    customer_name=payload.customer_name,
                    issue_date=payload.issue_date,
                    due_date=payload.due_date,
                    total_cents=payload.total_cents,
                    amount_due_cents=payload.amount_due_cents,
                    currency=payload.currency,
                    contact_id=contact.id if contact else None,
                )
                self.db.add(row)
                created += 1
            else:
                was_open = row.status not in {InvoiceStatus.PAID, InvoiceStatus.WRITTEN_OFF}
                row.number = payload.number
                row.customer_name = payload.customer_name
                row.due_date = payload.due_date
                row.total_cents = payload.total_cents
                row.amount_due_cents = payload.amount_due_cents
                if contact and row.contact_id is None:
                    row.contact_id = contact.id
                updated += 1
                if was_open and payload.amount_due_cents <= 0:
                    closed += 1

            row.status = self._status_for(payload)
            row.dispute_reason = payload.dispute_reason

        self.db.flush()
        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="collections",
            action="invoices.synced",
            detail={"source": source, "created": created, "updated": updated, "closed": closed},
        )
        return SyncResult(created=created, updated=updated, closed=closed, source=source)

    @staticmethod
    def _status_for(payload: InvoiceIn) -> InvoiceStatus:
        if payload.dispute_reason:
            return InvoiceStatus.DISPUTED
        if payload.amount_due_cents <= 0:
            return InvoiceStatus.PAID
        if payload.amount_due_cents < payload.total_cents:
            return InvoiceStatus.PART_PAID
        try:
            return InvoiceStatus(payload.status)
        except ValueError:
            return InvoiceStatus.OPEN

    def _link_contact(self, payload: InvoiceIn) -> Contact | None:
        """Attach the invoice to a contact so we know where to send reminders."""
        if not payload.customer_msisdn and not payload.customer_email:
            return None

        msisdn = normalise_msisdn(payload.customer_msisdn) if payload.customer_msisdn else None
        stmt = select(Contact).where(Contact.tenant_id == self.ctx.id)
        contact = None
        if msisdn:
            contact = self.db.execute(stmt.where(Contact.msisdn == msisdn)).scalar_one_or_none()
        if contact is None and payload.customer_email:
            contact = self.db.execute(
                stmt.where(Contact.email == payload.customer_email)
            ).scalar_one_or_none()

        if contact is None:
            contact = Contact(
                tenant_id=self.ctx.id,
                msisdn=msisdn,
                email=payload.customer_email,
                display_name=payload.customer_name,
                company_name=payload.customer_name,
                # Chasing payment on an invoice is performance of a contract,
                # not marketing — a different lawful basis with different rules.
                consent_basis=ConsentBasis.CONTRACT,
                consent_source="accounting_sync",
                consent_captured_at=datetime.now(UTC),
            )
            self.db.add(contact)
            self.db.flush()
        return contact

    # ── worklist ───────────────────────────────────────────────────────────

    def _invoice_views(self, as_of: date) -> tuple[list[ageing.InvoiceView], dict[str, Invoice]]:
        rows = (
            self.db.execute(
                select(Invoice).where(
                    Invoice.tenant_id == self.ctx.id,
                    Invoice.status.notin_([InvoiceStatus.PAID, InvoiceStatus.WRITTEN_OFF]),
                )
            )
            .scalars()
            .all()
        )

        # Total exposure per customer, so concentration risk is visible.
        exposure: dict[str, int] = {}
        for row in rows:
            exposure[row.customer_name] = exposure.get(row.customer_name, 0) + row.amount_due_cents

        promises = {
            p.invoice_id: p.promised_date
            for p in self.db.execute(
                select(PromiseToPay).where(
                    PromiseToPay.tenant_id == self.ctx.id,
                    PromiseToPay.kept.is_(None),
                    PromiseToPay.promised_date >= as_of,
                )
            ).scalars()
        }

        opted_out: set[uuid.UUID] = set(
            self.db.execute(
                select(Contact.id).where(
                    Contact.tenant_id == self.ctx.id, Contact.opted_out_at.is_not(None)
                )
            ).scalars()
        )

        views = [
            ageing.InvoiceView(
                invoice_id=str(row.id),
                number=row.number,
                customer_name=row.customer_name,
                amount_due_cents=row.amount_due_cents,
                due_date=row.due_date,
                status=row.status.value,
                disputed=row.status == InvoiceStatus.DISPUTED,
                last_contacted=row.last_contacted_at.date() if row.last_contacted_at else None,
                collection_stage=row.collection_stage,
                open_promise_date=promises.get(row.id),
                contact_opted_out=row.contact_id in opted_out if row.contact_id else False,
                customer_total_exposure_cents=exposure.get(row.customer_name),
            )
            for row in rows
        ]
        return views, {str(row.id): row for row in rows}

    def worklist(self, as_of: date | None = None) -> WorklistOut:
        as_of = as_of or date.today()
        views, _ = self._invoice_views(as_of)
        chase, suppressed = ageing.build_worklist(views, as_of)

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="collections",
            action="worklist.built",
            detail={"chase": len(chase), "suppressed": len(suppressed), "as_of": as_of.isoformat()},
        )

        return WorklistOut(
            as_of=as_of,
            total_outstanding_cents=sum(v.amount_due_cents for v in views),
            ageing=ageing.ageing_summary(views, as_of),
            chase=[
                WorklistItem(
                    invoice_id=uuid.UUID(c.invoice_id),
                    number=c.number,
                    customer_name=c.customer_name,
                    amount_due_cents=c.amount_due_cents,
                    days_overdue=c.days_overdue,
                    bucket=c.bucket,
                    stage=c.stage.value,
                    stage_name=c.stage.name,
                    tone=c.tone,
                    priority=c.priority,
                    reasons=c.reasons,
                    prescription_note=c.prescription_note,
                    requires_human=c.requires_human,
                )
                for c in chase
            ],
            suppressed=[
                SuppressedItem(invoice_id=uuid.UUID(s.invoice_id), number=s.number, reason=s.reason)
                for s in suppressed
            ],
        )

    # ── message drafting ───────────────────────────────────────────────────

    def draft_message(
        self, invoice_id: uuid.UUID, *, channel: str = "whatsapp", as_of: date | None = None
    ) -> DunningMessage:
        as_of = as_of or date.today()
        invoice = self.db.execute(
            select(Invoice).where(Invoice.id == invoice_id, Invoice.tenant_id == self.ctx.id)
        ).scalar_one()

        if invoice.status == InvoiceStatus.DISPUTED:
            raise ValueError("refusing to draft a reminder for a disputed invoice")
        if invoice.amount_due_cents <= 0:
            raise ValueError("invoice has nothing outstanding")

        stage = ageing.stage_for(invoice.due_date, as_of)
        overdue = ageing.days_overdue(invoice.due_date, as_of)
        profile = self.ctx.tenant.profile or {}

        facts = [
            f"Customer: {invoice.customer_name}",
            f"Invoice number: {invoice.number}",
            f"Amount outstanding: R{invoice.amount_due_cents / 100:,.2f}",
            f"Invoice date: {invoice.issue_date.isoformat()}",
            f"Due date: {invoice.due_date.isoformat()}",
            (
                f"Days overdue: {overdue}"
                if overdue > 0
                else f"Not yet due — due in {-overdue} day(s)"
            ),
            f"Channel: {channel}",
            f"Tone to use: {ageing.STAGE_TONE[stage]}",
            f"Escalation step: {stage.name} ({stage.value} of 5)",
        ]
        if invoice.last_contacted_at:
            facts.append(f"Last contacted: {invoice.last_contacted_at.date().isoformat()}")
        facts.append("\nWrite the message.")

        result = self.llm.structured(
            agent_instructions=prompts.DUNNING_INSTRUCTIONS,
            tenant_context=prompts.build_collections_context(
                business_name=self.ctx.tenant.name, profile=profile
            ),
            user_content="\n".join(facts),
            output_model=DunningMessage,
            max_tokens=1200,
            effort="medium",
        )

        message = result.output
        # The ladder, not the model, decides what needs a human.
        if stage.value >= ageing.DunningStage.FINAL.value:
            message = message.model_copy(
                update={
                    "requires_human_approval": True,
                    "approval_reason": (
                        f"stage {stage.name} carries legal weight and is never sent unreviewed"
                    ),
                }
            )

        action = CollectionAction(
            tenant_id=self.ctx.id,
            invoice_id=invoice.id,
            stage=stage.value,
            channel=channel,
            tone=ageing.STAGE_TONE[stage],
            body=message.body,
        )
        self.db.add(action)
        self.db.flush()

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="collections",
            action="dunning.drafted",
            subject_ref=invoice.number,
            detail={
                "stage": stage.name,
                "channel": channel,
                "requires_approval": message.requires_human_approval,
            },
            usage=result.usage,
        )
        return message

    def mark_sent(self, invoice_id: uuid.UUID, *, action_id: uuid.UUID, approved_by: str) -> dict:
        """Record that a drafted message actually went out.

        The workflow calls this after delivery, so ``last_contacted_at`` reflects
        what the customer received rather than what we generated.
        """
        invoice = self.db.execute(
            select(Invoice).where(Invoice.id == invoice_id, Invoice.tenant_id == self.ctx.id)
        ).scalar_one()
        action = self.db.execute(
            select(CollectionAction).where(
                CollectionAction.id == action_id, CollectionAction.tenant_id == self.ctx.id
            )
        ).scalar_one()

        now = datetime.now(UTC)
        action.sent_at = now
        action.approved_by = approved_by
        invoice.last_contacted_at = now
        invoice.collection_stage = max(invoice.collection_stage, action.stage)
        self.db.flush()

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="collections",
            action="dunning.sent",
            subject_ref=invoice.number,
            actor=approved_by,
            detail={"stage": action.stage, "channel": action.channel},
        )
        return {"invoice": invoice.number, "stage": invoice.collection_stage, "sent_at": now}

    # ── customer replies ───────────────────────────────────────────────────

    def interpret_reply(self, invoice_id: uuid.UUID, reply_text: str) -> PaymentPromise:
        invoice = self.db.execute(
            select(Invoice).where(Invoice.id == invoice_id, Invoice.tenant_id == self.ctx.id)
        ).scalar_one()

        result = self.llm.structured(
            agent_instructions=prompts.PROMISE_INSTRUCTIONS,
            tenant_context=prompts.build_collections_context(
                business_name=self.ctx.tenant.name, profile=self.ctx.tenant.profile or {}
            ),
            user_content=(
                f"Today's date: {date.today().isoformat()}\n"
                f"Invoice {invoice.number}, R{invoice.amount_due_cents / 100:,.2f} outstanding, "
                f"due {invoice.due_date.isoformat()}.\n\n"
                f"The customer replied:\n{redact_if_enabled(reply_text)}"
            ),
            output_model=PaymentPromise,
            max_tokens=1200,
            effort="medium",
        )
        promise = result.output

        if promise.is_dispute:
            # A dispute stops automated chasing immediately, before anything else.
            invoice.status = InvoiceStatus.DISPUTED
            invoice.dispute_reason = promise.dispute_summary
        elif promise.promise_detected and promise.promised_date:
            self.db.add(
                PromiseToPay(
                    tenant_id=self.ctx.id,
                    invoice_id=invoice.id,
                    promised_date=promise.promised_date,
                    promised_amount_cents=promise.promised_amount_cents or invoice.amount_due_cents,
                    notes=promise.suggested_action,
                )
            )

        self.db.flush()
        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="collections",
            action="reply.interpreted",
            subject_ref=invoice.number,
            detail={
                "promise": promise.promise_detected,
                "dispute": promise.is_dispute,
                "sentiment": promise.sentiment,
                "confidence": promise.confidence,
            },
            usage=result.usage,
        )
        return promise

    def review_promises(self, as_of: date | None = None) -> dict:
        """Mark promises kept or broken. Broken promises re-enter the worklist."""
        as_of = as_of or date.today()
        due = (
            self.db.execute(
                select(PromiseToPay).where(
                    PromiseToPay.tenant_id == self.ctx.id,
                    PromiseToPay.kept.is_(None),
                    PromiseToPay.promised_date < as_of,
                )
            )
            .scalars()
            .all()
        )

        kept = broken = 0
        for promise in due:
            invoice = self.db.get(Invoice, promise.invoice_id)
            if invoice is None:
                continue
            if invoice.amount_due_cents <= 0 or invoice.status == InvoiceStatus.PAID:
                promise.kept = True
                kept += 1
            else:
                promise.kept = False
                broken += 1

        self.db.flush()
        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="collections",
            action="promises.reviewed",
            detail={"kept": kept, "broken": broken, "as_of": as_of.isoformat()},
        )
        return {"kept": kept, "broken": broken}

    # ── reconciliation ─────────────────────────────────────────────────────

    def reconcile(self, bank_lines: list[dict]) -> ReconciliationOut:
        """Match bank statement lines to open invoices."""
        open_invoices = (
            self.db.execute(
                select(Invoice).where(
                    Invoice.tenant_id == self.ctx.id,
                    Invoice.status.notin_([InvoiceStatus.PAID, InvoiceStatus.WRITTEN_OFF]),
                )
            )
            .scalars()
            .all()
        )

        candidates = [
            {
                "number": i.number,
                "customer": i.customer_name,
                "amount": f"{i.amount_due_cents / 100:.2f}",
                "due": i.due_date.isoformat(),
            }
            for i in open_invoices
        ]

        import json

        result = self.llm.structured(
            agent_instructions=prompts.RECONCILIATION_INSTRUCTIONS,
            tenant_context=prompts.build_collections_context(
                business_name=self.ctx.tenant.name, profile=self.ctx.tenant.profile or {}
            ),
            user_content=(
                "Open invoices:\n"
                + json.dumps(candidates, sort_keys=True)
                + "\n\nBank statement lines:\n"
                + json.dumps(bank_lines, sort_keys=True)
                + "\n\nMatch them."
            ),
            output_model=ReconciliationOut,
            max_tokens=8000,
        )

        out = result.output
        # Anything not an exact match goes to a human, whatever the model said.
        matches = [
            m.model_copy(update={"requires_review": True}) if m.match_type != "exact" else m
            for m in out.matches
        ]
        out = ReconciliationOut(
            matches=matches,
            unmatched_count=sum(1 for m in matches if m.match_type == "unmatched"),
            review_count=sum(1 for m in matches if m.requires_review),
        )

        audit.record(
            self.db,
            tenant_id=self.ctx.id,
            agent="collections",
            action="bank.reconciled",
            detail={
                "lines": len(bank_lines),
                "matched": len(matches) - out.unmatched_count,
                "review": out.review_count,
            },
            usage=result.usage,
        )
        return out

    def receivables_total(self) -> int:
        return int(
            self.db.execute(
                select(func.coalesce(func.sum(Invoice.amount_due_cents), 0)).where(
                    Invoice.tenant_id == self.ctx.id,
                    Invoice.status.notin_([InvoiceStatus.PAID, InvoiceStatus.WRITTEN_OFF]),
                )
            ).scalar_one()
        )
