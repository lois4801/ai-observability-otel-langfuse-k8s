"""PII-safe redaction for prompts, span attributes, and exported telemetry."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._\-+/=]{8,}", re.IGNORECASE)
OPENAI_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b")
AWS_KEY_RE = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
GITHUB_TOKEN_RE = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b")
GENERIC_SECRET_RE = re.compile(
    r"(?i)\b(?:api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[^\s'\"]{6,}"
)
PHONE_RE = re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")

REDACTED = "[REDACTED]"

_PATTERNS: tuple[re.Pattern[str], ...] = (
    EMAIL_RE,
    BEARER_RE,
    OPENAI_KEY_RE,
    AWS_KEY_RE,
    GITHUB_TOKEN_RE,
    JWT_RE,
    GENERIC_SECRET_RE,
    PHONE_RE,
)

SENSITIVE_KEY_RE = re.compile(
    r"(?i)(^|[._-])(authorization|api[_-]?key|secret|token|password|credential|cookie)($|[._-])"
)


def redact_text(value: str) -> str:
    """Return ``value`` with emails, credentials, tokens, and phone numbers removed."""
    redacted = value
    for pattern in _PATTERNS:
        redacted = pattern.sub(REDACTED, redacted)
    return redacted


def redact_value(value: Any) -> Any:
    """Recursively redact strings inside scalars, mappings, and sequences."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return redact_mapping(value)
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return [redact_value(item) for item in value]
    return value


def redact_mapping(attributes: Mapping[str, Any]) -> dict[str, Any]:
    """Redact sensitive keys entirely and scrub PII inside remaining values."""
    cleaned: dict[str, Any] = {}
    for key, value in attributes.items():
        if SENSITIVE_KEY_RE.search(str(key)):
            cleaned[str(key)] = REDACTED
            continue
        cleaned[str(key)] = redact_value(value)
    return cleaned


def contains_pii(value: str) -> bool:
    """Return True when ``value`` still contains a recognized secret or identifier."""
    return any(pattern.search(value) for pattern in _PATTERNS)
