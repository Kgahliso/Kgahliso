"""Service-to-service authentication and credential encryption.

n8n is the only caller of these services. Rather than a long-lived bearer token
sitting in a workflow node, every request is signed:

    X-Technocede-Timestamp: 1766400000
    X-Technocede-Signature: sha256=<hex hmac over "{timestamp}.{raw_body}">

The timestamp is checked against a skew window so a captured request cannot be
replayed a day later, and signatures are compared in constant time.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Header, HTTPException, Request, status

from app.config import get_settings


def build_signature(secret: str, timestamp: str, body: bytes) -> str:
    """Return the signature header value for a request body."""
    payload = timestamp.encode() + b"." + body
    digest = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def signature_is_valid(secret: str, timestamp: str, body: bytes, provided: str) -> bool:
    expected = build_signature(secret, timestamp, body)
    return hmac.compare_digest(expected, provided)


async def verify_signature(
    request: Request,
    x_technocede_timestamp: str = Header(default=""),
    x_technocede_signature: str = Header(default=""),
) -> None:
    """FastAPI dependency enforcing the HMAC contract on protected routes."""
    settings = get_settings()

    if not x_technocede_timestamp or not x_technocede_signature:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="missing signature headers"
        )

    try:
        sent_at = int(x_technocede_timestamp)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="malformed timestamp"
        ) from exc

    if abs(int(time.time()) - sent_at) > settings.hmac_max_skew_seconds:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="signature timestamp outside window"
        )

    body = await request.body()
    if not signature_is_valid(
        settings.n8n_hmac_secret, x_technocede_timestamp, body, x_technocede_signature
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="bad signature")


# ── Credential encryption ───────────────────────────────────────────────────


class CredentialCipher:
    """Envelope for tenant third-party credentials.

    In production the Fernet key itself lives in AWS Secrets Manager and is
    rotated on a schedule; ciphertext in Postgres is useless without it, which
    keeps a database snapshot from being a credential breach.
    """

    def __init__(self, key: str | None = None) -> None:
        key = key or get_settings().credential_encryption_key
        if not key:
            raise RuntimeError(
                "CREDENTIAL_ENCRYPTION_KEY is not set — refusing to store credentials in the clear"
            )
        self._fernet = Fernet(key.encode() if isinstance(key, str) else key)

    def encrypt(self, payload: dict[str, Any]) -> str:
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return self._fernet.encrypt(raw).decode()

    def decrypt(self, ciphertext: str) -> dict[str, Any]:
        try:
            return json.loads(self._fernet.decrypt(ciphertext.encode()).decode())
        except InvalidToken as exc:
            raise RuntimeError("credential could not be decrypted — wrong or rotated key") from exc
