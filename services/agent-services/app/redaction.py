"""PII redaction applied before text leaves the tenant boundary.

POPIA does not forbid sending personal information to a processor, but it does
require that we only process what is necessary (s10) and that we can show the
safeguards we applied (s19). Stripping identifiers the model does not need to
do its job is the cheapest safeguard available, and it is the one clients ask
about first in a security review.

What we deliberately do *not* redact: first names and company names. The agents
write customer-facing copy, and stripping the name produces obviously robotic
output. Names are low-risk relative to an ID number or a bank account.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# South African ID number: YYMMDD SSSS C A Z (13 digits).
SA_ID_RE = re.compile(r"\b(\d{6})(\d{4})(\d)(\d)(\d)\b")
# Local mobile/landline, with or without +27.
SA_PHONE_RE = re.compile(r"(?:\+27|0)(?:\s|-)?\d{2}(?:\s|-)?\d{3}(?:\s|-)?\d{4}\b")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
# SA bank accounts are 6-11 digits; require a nearby cue word to avoid eating
# invoice numbers and order references.
BANK_ACCOUNT_RE = re.compile(
    r"\b(?:acc(?:ount)?(?:\s*(?:no|number|nr))?|a/c|iban)\b\W{0,4}([A-Z]{0,2}\d{6,20})",
    re.IGNORECASE,
)
CARD_RE = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")  # ends on a digit, never eats the space
VAT_RE = re.compile(r"\b4\d{9}\b")  # SA VAT numbers start with 4 and are 10 digits


@dataclass
class RedactionResult:
    text: str
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def redacted_anything(self) -> bool:
        return any(self.counts.values())


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def redact(text: str, *, keep_vat: bool = False) -> RedactionResult:
    """Replace high-risk identifiers with typed placeholders.

    Placeholders are typed (``[SA_ID]``, ``[PHONE]``) rather than a generic
    block so the model still understands the shape of what it is looking at.
    """
    if not text:
        return RedactionResult(text=text or "", counts={})

    counts: dict[str, int] = {}

    def _sub(pattern: re.Pattern[str], label: str, source: str, repl: str | None = None) -> str:
        replacement = repl if repl is not None else f"[{label}]"
        new, n = pattern.subn(replacement, source)
        if n:
            counts[label] = counts.get(label, 0) + n
        return new

    out = text

    # Card numbers first — a Luhn-valid 16-digit run must not be mistaken for
    # anything else. Non-Luhn runs are left alone (they are usually references).
    def _card_repl(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            counts["CARD"] = counts.get("CARD", 0) + 1
            return "[CARD]"
        return match.group(0)

    out = CARD_RE.sub(_card_repl, out)
    out = _sub(SA_ID_RE, "SA_ID", out)
    out = _sub(BANK_ACCOUNT_RE, "BANK_ACCOUNT", out, repl=r"account [BANK_ACCOUNT]")
    out = _sub(EMAIL_RE, "EMAIL", out)
    out = _sub(SA_PHONE_RE, "PHONE", out)
    if not keep_vat:
        out = _sub(VAT_RE, "VAT_NUMBER", out)

    return RedactionResult(text=out, counts=counts)


def redact_if_enabled(text: str, **kwargs: object) -> str:
    from app.config import get_settings

    if not get_settings().pii_redaction_enabled:
        return text
    return redact(text, **kwargs).text  # type: ignore[arg-type]
