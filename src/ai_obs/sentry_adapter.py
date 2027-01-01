"""Sentry-compatible structured error capture and AI-pipeline breadcrumbs."""

from __future__ import annotations

import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from ai_obs.redaction import redact_mapping, redact_text

BreadcrumbKind = Literal[
    "prompt_guardrail_block",
    "upstream_timeout",
    "fallback_trigger",
    "export_failure",
]

_CATEGORY = {
    "prompt_guardrail_block": "ai.guardrail",
    "upstream_timeout": "ai.upstream",
    "fallback_trigger": "ai.fallback",
    "export_failure": "ai.export",
}

_LEVEL = {
    "prompt_guardrail_block": "warning",
    "upstream_timeout": "error",
    "fallback_trigger": "warning",
    "export_failure": "error",
}


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass
class Breadcrumb:
    kind: BreadcrumbKind
    message: str
    trace_id: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=_now)

    def to_sentry(self) -> dict[str, Any]:
        payload = redact_mapping(self.data)
        if self.trace_id:
            payload["trace_id"] = self.trace_id
        return {
            "timestamp": self.timestamp,
            "type": "default",
            "category": _CATEGORY[self.kind],
            "level": _LEVEL[self.kind],
            "message": redact_text(self.message),
            "data": payload,
        }


class SentryBreadcrumbRecorder:
    """Record AI-pipeline breadcrumbs and build Sentry-compatible error events."""

    def __init__(self, maxlen: int = 100) -> None:
        self._breadcrumbs: deque[Breadcrumb] = deque(maxlen=maxlen)
        self.events: list[dict[str, Any]] = []

    def add(
        self,
        kind: BreadcrumbKind,
        message: str,
        *,
        trace_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> Breadcrumb:
        crumb = Breadcrumb(
            kind=kind,
            message=message,
            trace_id=trace_id,
            data=data or {},
        )
        self._breadcrumbs.append(crumb)
        return crumb

    def breadcrumbs(self) -> list[dict[str, Any]]:
        return [crumb.to_sentry() for crumb in self._breadcrumbs]

    def capture_error(
        self,
        message: str,
        *,
        trace_id: str | None = None,
        span_id: str | None = None,
        level: str = "error",
        tags: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        event_id = uuid.uuid4().hex
        safe_tags = {key: redact_text(value) for key, value in (tags or {}).items()}
        if trace_id:
            safe_tags["trace_id"] = trace_id
        event: dict[str, Any] = {
            "event_id": event_id,
            "timestamp": _now(),
            "platform": "python",
            "level": level,
            "logger": "ai_obs",
            "message": redact_text(message),
            "breadcrumbs": {"values": self.breadcrumbs()},
            "tags": safe_tags,
            "extra": redact_mapping(extra or {}),
            "contexts": {
                "trace": {
                    "trace_id": trace_id or "",
                    "span_id": span_id or "",
                    "op": "ai.infer",
                }
            },
        }
        self.events.append(event)
        return event

    def clear(self) -> None:
        self._breadcrumbs.clear()
        self.events.clear()
