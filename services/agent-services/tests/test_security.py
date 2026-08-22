"""HMAC signing on the n8n -> service boundary."""

import time

import pytest
from fastapi import HTTPException

from app.security import CredentialCipher, build_signature, signature_is_valid, verify_signature


def test_signature_round_trips():
    sig = build_signature("secret", "1766400000", b'{"a":1}')
    assert sig.startswith("sha256=")
    assert signature_is_valid("secret", "1766400000", b'{"a":1}', sig)


def test_signature_rejects_a_tampered_body():
    sig = build_signature("secret", "1766400000", b'{"amount":100}')
    assert not signature_is_valid("secret", "1766400000", b'{"amount":999999}', sig)


def test_signature_rejects_a_different_secret():
    sig = build_signature("secret", "1766400000", b"{}")
    assert not signature_is_valid("other-secret", "1766400000", b"{}", sig)


def test_signature_is_bound_to_its_timestamp():
    """Otherwise a captured request could be replayed with a fresh timestamp."""
    sig = build_signature("secret", "1766400000", b"{}")
    assert not signature_is_valid("secret", "1766400001", b"{}", sig)


class _Request:
    def __init__(self, body: bytes) -> None:
        self._body = body

    async def body(self) -> bytes:
        return self._body


@pytest.mark.asyncio
async def test_verify_accepts_a_current_signature():
    from app.config import get_settings

    secret = get_settings().n8n_hmac_secret
    body = b'{"msisdn":"+27821234567"}'
    ts = str(int(time.time()))
    await verify_signature(_Request(body), ts, build_signature(secret, ts, body))


@pytest.mark.asyncio
async def test_verify_rejects_a_stale_timestamp():
    from app.config import get_settings

    secret = get_settings().n8n_hmac_secret
    body = b"{}"
    ts = str(int(time.time()) - 86_400)
    with pytest.raises(HTTPException) as exc:
        await verify_signature(_Request(body), ts, build_signature(secret, ts, body))
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_verify_rejects_missing_headers():
    with pytest.raises(HTTPException):
        await verify_signature(_Request(b"{}"), "", "")


def test_credentials_encrypt_and_decrypt():
    cipher = CredentialCipher()
    payload = {"access_token": "xero-secret-token", "refresh_token": "r"}
    ciphertext = cipher.encrypt(payload)
    assert "xero-secret-token" not in ciphertext
    assert cipher.decrypt(ciphertext) == payload


def test_credentials_cannot_be_read_with_a_rotated_key():
    from cryptography.fernet import Fernet

    ciphertext = CredentialCipher().encrypt({"a": "b"})
    with pytest.raises(RuntimeError):
        CredentialCipher(Fernet.generate_key().decode()).decrypt(ciphertext)


@pytest.mark.asyncio
async def test_a_get_request_signs_the_empty_body():
    """A GET carries no body, so the signature must cover the empty string.

    Signing "{}" while sending nothing makes a correct secret look like an
    auth failure, which is a miserable thing to debug in a client's n8n
    instance. Both callers — scripts/call_api.py and n8n/snippets/sign-request.js
    — follow this convention.
    """
    from app.config import get_settings

    secret = get_settings().n8n_hmac_secret
    ts = str(int(time.time()))
    await verify_signature(_Request(b""), ts, build_signature(secret, ts, b""))


def test_signing_empty_body_differs_from_signing_an_empty_object():
    """Guards the convention itself: these must not be interchangeable."""
    assert build_signature("s", "1766400000", b"") != build_signature("s", "1766400000", b"{}")
