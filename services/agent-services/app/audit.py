"""Append-only audit trail.

Two audiences: the client's information officer (POPIA s19/s55 — "show me what
you did with my customers' data") and our own support desk. Writing an audit row
is never optional on a path that produces customer-facing text or spends tokens.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.llm import Usage
from app.models import AuditEvent

logger = logging.getLogger(__name__)


def record(
    db: Session,
    *,
    tenant_id: uuid.UUID | None,
    agent: str,
    action: str,
    subject_ref: str | None = None,
    actor: str = "agent",
    outcome: str = "ok",
    detail: dict[str, Any] | None = None,
    usage: Usage | None = None,
) -> AuditEvent:
    event = AuditEvent(
        tenant_id=tenant_id,
        agent=agent,
        action=action,
        actor=actor,
        subject_ref=subject_ref,
        outcome=outcome,
        detail=detail or {},
    )
    if usage is not None:
        event.llm_model = usage.model
        event.input_tokens = usage.input_tokens
        event.output_tokens = usage.output_tokens
        event.cached_tokens = usage.cache_read_tokens
        event.latency_ms = usage.latency_ms

    db.add(event)
    db.flush()
    return event
