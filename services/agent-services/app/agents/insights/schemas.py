"""Structured contracts for the Executive Business Intelligence agent."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class MetricOut(BaseModel):
    key: str
    label: str
    value: float
    unit: str
    prior: float | None
    change_pct: float | None
    is_adverse: bool
    display: str


class AlertOut(BaseModel):
    severity: str
    title: str
    detail: str
    source_agent: str


class BriefNarrative(BaseModel):
    """What the model adds on top of the numbers."""

    headline: str = Field(
        description="One sentence an owner can read on a phone screen. The single "
        "most important thing about this period."
    )
    narrative: str = Field(
        description="Under 200 words. What happened, why it matters, what is changing. "
        "Plain English, no dashboard jargon, no markdown."
    )
    actions: list[str] = Field(
        description="Two to four specific things to do this week, in priority order, "
        "each starting with a verb and naming who or what it concerns"
    )
    watch_items: list[str] = Field(
        default_factory=list,
        description="Things that are not yet a problem but would be if the trend holds",
    )
    good_news: str | None = Field(
        default=None, description="Something genuinely going well, if there is anything"
    )


class ExecutiveBriefOut(BaseModel):
    as_of: date
    period_days: int
    headline: str
    narrative: str
    actions: list[str]
    watch_items: list[str]
    good_news: str | None
    metrics: list[MetricOut]
    alerts: list[AlertOut]
    coverage_note: str = Field(
        description="Which agents contributed, so the client knows what the brief does not cover"
    )


class AskIn(BaseModel):
    question: str


class AskOut(BaseModel):
    answer: str = Field(description="Plain-English answer grounded only in the supplied metrics")
    metrics_used: list[str] = Field(description="Metric keys the answer relies on")
    answerable: bool = Field(
        description="False when the supplied data cannot answer the question"
    )
    what_would_be_needed: str | None = Field(
        default=None, description="When not answerable, what data would be required"
    )
