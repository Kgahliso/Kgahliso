"""Technocede agent services — HTTP entrypoint.

Orchestration lives in n8n. This process owns the parts that would be painful
or unauditable inside a workflow canvas: prompt construction and caching,
scoring maths, deadline arithmetic, POPIA controls, and the tenant datastore.

Every ``/v1`` route is HMAC-signed by the caller and tenant-scoped.
"""

from __future__ import annotations

import logging

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from starlette.requests import Request

from app.config import get_settings
from app.llm import LLMError, LLMRefusal
from app.routers import bi, collections, compliance, health, sales, tenders, tenants
from app.security import verify_signature

settings = get_settings()
logging.basicConfig(level=settings.log_level)

app = FastAPI(
    title="Technocede Agent Services",
    version="0.1.0",
    description=(
        "Domain services behind the Technocede agent suite for South African SMEs. "
        "Called exclusively by signed n8n workflows."
    ),
)

# Health is unsigned so the load balancer can reach it.
app.include_router(health.router)

signed = [Depends(verify_signature)]
app.include_router(tenants.router, prefix="/v1", dependencies=signed)
app.include_router(sales.router, prefix="/v1", dependencies=signed)
app.include_router(tenders.router, prefix="/v1", dependencies=signed)
app.include_router(collections.router, prefix="/v1", dependencies=signed)
app.include_router(compliance.router, prefix="/v1", dependencies=signed)
app.include_router(bi.router, prefix="/v1", dependencies=signed)


@app.exception_handler(LLMRefusal)
async def _refusal_handler(_: Request, exc: LLMRefusal) -> JSONResponse:
    """A refusal is a routing signal, not a crash — hand the item to a human."""
    return JSONResponse(
        status_code=422,
        content={
            "error": "llm_refusal",
            "category": exc.category,
            "detail": str(exc),
            "action": "escalate_to_human",
        },
    )


@app.exception_handler(LLMError)
async def _llm_error_handler(_: Request, exc: LLMError) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"error": "llm_unavailable", "detail": str(exc), "action": "retry_with_backoff"},
    )
