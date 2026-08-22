"""Structured contracts for the SARS & Compliance Intelligence agent."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class ComplianceProfileIn(BaseModel):
    financial_year_end_month: int = Field(default=2, ge=1, le=12)
    vat_registered: bool = False
    vat_category: str = Field(default="B", description="A, B or C")
    has_employees: bool = False
    provisional_taxpayer: bool = True
    incorporation_date: date | None = None
    exclude_codes: list[str] = Field(default_factory=list)
    include_optional: bool = False


class ObligationOut(BaseModel):
    code: str
    name: str
    authority: str
    period_key: str
    period_start: date | None
    period_end: date | None
    due_date: date
    days_until_due: int
    status: str
    is_provisional_date: bool
    provisional_note: str | None
    checklist: list[str]
    penalty_note: str | None
    variant: str | None = None


class CalendarOut(BaseModel):
    as_of: date
    disclaimer: str
    overdue: list[ObligationOut]
    due_soon: list[ObligationOut]
    upcoming: list[ObligationOut]


class ComplianceBriefing(BaseModel):
    """The plain-English message sent to the business owner."""

    headline: str = Field(description="One line: the single most urgent thing")
    body: str = Field(
        description="Under 180 words, plain English, no tax jargon left unexplained. "
        "WhatsApp-friendly: short lines, no markdown."
    )
    priority_actions: list[str] = Field(
        description="Concrete next steps in order, each starting with a verb"
    )
    documents_to_gather: list[str] = Field(default_factory=list)
    risk_note: str | None = Field(
        default=None,
        description="Only when non-compliance has a knock-on consequence such as "
        "losing Tax Compliance Status and with it the ability to bid on tenders",
    )


class RegistrationCheck(BaseModel):
    """Whether the business should be registered for something it is not."""

    should_register_for_vat: bool
    vat_reasoning: str
    is_compulsory: bool = Field(
        description="True when the compulsory registration threshold appears to be exceeded"
    )
    other_flags: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)


class SubmissionIn(BaseModel):
    obligation_code: str
    period_key: str
    reference: str | None = None
    amount_cents: int | None = None
    submitted_on: date | None = None
    notes: str | None = None
