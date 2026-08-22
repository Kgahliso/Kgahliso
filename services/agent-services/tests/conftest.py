"""Test fixtures.

The suite runs against a real Postgres because the schema uses JSONB, native
enums and UUID columns — a SQLite stand-in would pass tests that production
would fail. ``TEST_DATABASE_URL`` points at a throwaway database.

The LLM is always stubbed. We test our orchestration, guardrails and
arithmetic; we do not spend tokens asserting that the model can write a
sentence.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass

import pytest

os.environ.setdefault(
    "DATABASE_URL",
    os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://technocede@/technocede?host=/var/tmp&port=55432",
    ),
)
os.environ.setdefault("N8N_HMAC_SECRET", "test-secret-not-used-in-production")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-never-called")

from cryptography.fernet import Fernet  # noqa: E402

os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.deps import TenantContext  # noqa: E402
from app.llm import Usage  # noqa: E402
from app.models import AgentSlug, AgentSubscription, SubscriptionStatus, Tenant  # noqa: E402


@dataclass
class _StubResult:
    output: object
    usage: Usage


class StubLLM:
    """Returns queued responses instead of calling Anthropic.

    Records every call so tests can assert on what was actually sent — in
    particular that the cached blocks stayed byte-identical across calls.
    """

    def __init__(self) -> None:
        self.queue: list[object] = []
        self.calls: list[dict] = []

    def queue_response(self, output: object) -> None:
        self.queue.append(output)

    def structured(self, **kwargs):
        self.calls.append(kwargs)
        if not self.queue:
            raise AssertionError(
                f"StubLLM called with no queued response (call #{len(self.calls)})"
            )
        return _StubResult(
            output=self.queue.pop(0),
            usage=Usage(
                input_tokens=100,
                output_tokens=50,
                cache_read_tokens=900,
                model="stub",
                latency_ms=1,
            ),
        )


@pytest.fixture(scope="session", autouse=True)
def _schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
        session.rollback()
    finally:
        session.close()


@pytest.fixture
def tenant(db) -> Tenant:
    row = Tenant(
        slug=f"test-{uuid.uuid4().hex[:8]}",
        name="Mahlangu Civils (Pty) Ltd",
        registration_number="2019/123456/07",
        vat_number="4123456789",
        paye_reference="7123456789",
        bbbee_level=1,
        cidb_grading="6CE",
        csd_supplier_number="MAAA1234567",
        industry="Civil construction",
        financial_year_end_month=2,
        profile={
            "tone_of_voice": "warm and direct",
            "categories": ["civil construction", "water reticulation"],
            "provinces": ["Gauteng"],
            "banking_details": "FNB, branch 250655, account 62012345678",
            "compliance": {"vat_category": "B", "incorporation_date": "2019-07-15"},
        },
    )
    db.add(row)
    db.flush()
    for agent in AgentSlug:
        db.add(
            AgentSubscription(
                tenant_id=row.id, agent=agent, status=SubscriptionStatus.ACTIVE, plan="growth"
            )
        )
    db.flush()
    return row


@pytest.fixture
def ctx(tenant, db) -> TenantContext:
    return TenantContext(tenant=tenant, db=db)


@pytest.fixture
def llm() -> StubLLM:
    return StubLLM()
