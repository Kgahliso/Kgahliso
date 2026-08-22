"""Runtime configuration.

Everything is environment-driven so the same image runs locally, in staging and
in production (AWS af-south-1). Secrets are injected from AWS Secrets Manager in
production; a local ``.env`` is used for development only.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "local"
    log_level: str = "INFO"

    # ── Anthropic ──────────────────────────────────────────────────────────
    anthropic_api_key: str = ""
    llm_model: str = "claude-opus-5"
    llm_effort: str = "high"
    llm_max_tokens: int = 8000
    llm_timeout_seconds: float = 120.0

    # ── Datastores ─────────────────────────────────────────────────────────
    database_url: str = "postgresql+psycopg://technocede:technocede@localhost:5432/technocede"
    redis_url: str = "redis://localhost:6379/0"

    # ── Service-to-service auth ────────────────────────────────────────────
    # n8n signs every request with HMAC-SHA256 over (timestamp + body).
    n8n_hmac_secret: str = "local-dev-secret-change-me-in-production"
    hmac_max_skew_seconds: int = 300

    # Fernet key protecting tenant credentials at rest.
    credential_encryption_key: str = ""

    # ── POPIA / data governance ────────────────────────────────────────────
    pii_redaction_enabled: bool = True
    data_residency_region: str = "af-south-1"
    conversation_retention_days: int = 365

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
