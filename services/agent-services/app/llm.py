"""Anthropic client wrapper shared by all five agents.

Two things matter commercially here and they drive the whole design:

**1. Cost per tenant.** Every agent has a large, frozen instruction block and a
per-tenant context block (catalogue, company profile, tone rules) that is stable
for days at a time. Prompt caching is a prefix match, so we lay the request out
strictly stable-to-volatile:

    tools → system[0] agent instructions (cached)
          → system[1] tenant context     (cached)
          → messages  the actual request (volatile)

Anything time-varying — timestamps, request IDs, "today is ..." — belongs in the
messages, never in the system blocks. A ``datetime.now()`` in a system prompt
silently costs us the entire cache and nobody notices until the invoice.

**2. Structured output.** The agents feed downstream automation, not a chat
window. Every call returns a validated Pydantic model via ``messages.parse()``
so an n8n node can branch on a field instead of regexing prose.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Generic, TypeVar

import anthropic
from pydantic import BaseModel

from app.config import get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """Raised when the model call fails in a way the caller must handle."""


class LLMRefusal(LLMError):
    """The model declined the request (``stop_reason == "refusal"``)."""

    def __init__(self, category: str | None, explanation: str | None) -> None:
        super().__init__(f"model refused the request (category={category}): {explanation}")
        self.category = category
        self.explanation = explanation


@dataclass
class Usage:
    """Token accounting, written to the audit log so we can price the product."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    latency_ms: int = 0
    model: str = ""

    @property
    def cache_hit_ratio(self) -> float:
        billed_input = self.input_tokens + self.cache_read_tokens
        return self.cache_read_tokens / billed_input if billed_input else 0.0


@dataclass
class LLMResult(Generic[T]):
    output: T
    usage: Usage


class LLMClient:
    """Thin, opinionated wrapper. Agents never touch the SDK directly."""

    def __init__(self, client: anthropic.Anthropic | None = None) -> None:
        settings = get_settings()
        self._settings = settings
        self._client = client or anthropic.Anthropic(
            api_key=settings.anthropic_api_key or None,
            timeout=settings.llm_timeout_seconds,
            max_retries=3,
        )

    def structured(
        self,
        *,
        agent_instructions: str,
        tenant_context: str,
        user_content: str,
        output_model: type[T],
        max_tokens: int | None = None,
        effort: str | None = None,
    ) -> LLMResult[T]:
        """Run one turn and return a validated ``output_model`` instance.

        ``agent_instructions`` and ``tenant_context`` must both be stable across
        requests — they are the cached prefix. Put the volatile part of the
        request (the customer's message, today's date, the invoice list) in
        ``user_content``.
        """
        settings = self._settings
        system = [
            {
                "type": "text",
                "text": agent_instructions,
                "cache_control": {"type": "ephemeral"},
            },
            {
                "type": "text",
                "text": tenant_context,
                # 1h TTL: tenant context changes when the client edits their
                # catalogue or profile, i.e. rarely, so the longer window pays
                # for itself on low-traffic tenants.
                "cache_control": {"type": "ephemeral", "ttl": "1h"},
            },
        ]

        started = time.perf_counter()
        try:
            response = self._client.messages.parse(
                model=settings.llm_model,
                max_tokens=max_tokens or settings.llm_max_tokens,
                system=system,
                messages=[{"role": "user", "content": user_content}],
                output_format=output_model,
                thinking={"type": "adaptive"},
                output_config={"effort": effort or settings.llm_effort},
            )
        except anthropic.RateLimitError as exc:
            raise LLMError("rate limited by the Anthropic API") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"model call failed with {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("could not reach the Anthropic API") from exc

        latency_ms = int((time.perf_counter() - started) * 1000)

        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            raise LLMRefusal(
                category=getattr(details, "category", None),
                explanation=getattr(details, "explanation", None),
            )

        usage = Usage(
            input_tokens=getattr(response.usage, "input_tokens", 0) or 0,
            output_tokens=getattr(response.usage, "output_tokens", 0) or 0,
            cache_read_tokens=getattr(response.usage, "cache_read_input_tokens", 0) or 0,
            cache_creation_tokens=getattr(response.usage, "cache_creation_input_tokens", 0) or 0,
            latency_ms=latency_ms,
            model=settings.llm_model,
        )

        parsed = response.parsed_output
        if parsed is None:
            raise LLMError("model returned no parseable structured output")

        if usage.cache_read_tokens == 0 and usage.input_tokens > 2000:
            # Loud on purpose: a silent cache miss is a margin leak, and the
            # usual cause is someone interpolating a timestamp into a prompt.
            logger.warning(
                "prompt cache miss on a large request (input=%s tokens) — check prefix stability",
                usage.input_tokens,
            )

        return LLMResult(output=parsed, usage=usage)


_client: LLMClient | None = None


def get_llm() -> LLMClient:
    """FastAPI dependency. One client per process; the SDK is thread-safe."""
    global _client
    if _client is None:
        _client = LLMClient()
    return _client
