"""Langfuse-compatible trace, generation, and score ingestion client."""

from __future__ import annotations

import asyncio
import base64
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from ai_obs.redaction import redact_value

INGESTION_PATH = "/api/public/ingestion"


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _event(event_type: str, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "type": event_type,
        "timestamp": _now(),
        "body": body,
    }


def build_trace_event(
    *,
    trace_id: str,
    name: str,
    input_payload: Any = None,
    output_payload: Any = None,
    metadata: dict[str, Any] | None = None,
    user_id: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": trace_id,
        "name": name,
        "timestamp": _now(),
    }
    if input_payload is not None:
        body["input"] = redact_value(input_payload)
    if output_payload is not None:
        body["output"] = redact_value(output_payload)
    if metadata:
        body["metadata"] = redact_value(metadata)
    if user_id:
        body["userId"] = redact_value(user_id)
    if session_id:
        body["sessionId"] = session_id
    return _event("trace-create", body)


def build_generation_event(
    *,
    trace_id: str,
    name: str,
    model: str,
    input_payload: Any,
    output_payload: Any,
    input_tokens: int,
    output_tokens: int,
    estimated_cost_usd: float,
    finish_reason: str,
    generation_id: str | None = None,
    latency_ms: float | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": generation_id or str(uuid.uuid4()),
        "traceId": trace_id,
        "name": name,
        "model": model,
        "input": redact_value(input_payload),
        "output": redact_value(output_payload),
        "usage": {
            "input": int(input_tokens),
            "output": int(output_tokens),
            "total": int(input_tokens) + int(output_tokens),
            "unit": "TOKENS",
            "inputCost": None,
            "outputCost": None,
            "totalCost": float(estimated_cost_usd),
        },
        "usageDetails": {
            "input": int(input_tokens),
            "output": int(output_tokens),
            "total": int(input_tokens) + int(output_tokens),
        },
        "costDetails": {"total": float(estimated_cost_usd)},
        "metadata": {
            "finish_reason": finish_reason,
            "estimated_cost_usd": float(estimated_cost_usd),
        },
    }
    if latency_ms is not None:
        body["metadata"]["latency_ms"] = float(latency_ms)
    return _event("generation-create", body)


def build_score_event(
    *,
    trace_id: str,
    name: str,
    value: float,
    comment: str | None = None,
    observation_id: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "traceId": trace_id,
        "name": name,
        "value": float(value),
        "dataType": "NUMERIC",
    }
    if comment:
        body["comment"] = redact_value(comment)
    if observation_id:
        body["observationId"] = observation_id
    return _event("score-create", body)


def build_ingestion_batch(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Wrap Langfuse ingestion events in the public batch envelope."""
    allowed = {"trace-create", "generation-create", "score-create"}
    for event in events:
        if event.get("type") not in allowed:
            raise ValueError(f"unsupported Langfuse event type: {event.get('type')}")
    return {"batch": events}


@dataclass
class DeadLetter:
    payload: dict[str, Any]
    error: str
    attempts: int
    recorded_at: str = field(default_factory=_now)


@dataclass
class ExportResult:
    ok: bool
    status_code: int | None
    attempts: int
    dead_lettered: bool
    detail: str


class LangfuseExporter:
    """Async HTTP client for Langfuse ``POST /api/public/ingestion``.

    Retries transient failures and stores exhausted batches in a dead-letter queue.
    """

    def __init__(
        self,
        base_url: str,
        public_key: str,
        secret_key: str,
        *,
        timeout_s: float = 2.0,
        max_attempts: int = 3,
        backoff_s: float = 0.01,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.public_key = public_key
        self.secret_key = secret_key
        self.timeout_s = timeout_s
        self.max_attempts = max_attempts
        self.backoff_s = backoff_s
        self.transport = transport
        self.dead_letters: list[DeadLetter] = []

    def _headers(self) -> dict[str, str]:
        token = base64.b64encode(f"{self.public_key}:{self.secret_key}".encode()).decode()
        return {
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json",
        }

    async def export_batch(self, events: list[dict[str, Any]]) -> ExportResult:
        payload = build_ingestion_batch(events)
        url = f"{self.base_url}{INGESTION_PATH}"
        last_error = "no attempt"
        last_status: int | None = None
        attempts = 0
        async with httpx.AsyncClient(
            timeout=self.timeout_s,
            transport=self.transport,
        ) as client:
            for attempt in range(1, self.max_attempts + 1):
                attempts = attempt
                try:
                    response = await client.post(url, json=payload, headers=self._headers())
                    last_status = response.status_code
                    if 200 <= response.status_code < 300:
                        return ExportResult(
                            ok=True,
                            status_code=response.status_code,
                            attempts=attempts,
                            dead_lettered=False,
                            detail="accepted",
                        )
                    last_error = f"HTTP {response.status_code}"
                    if response.status_code < 500 and response.status_code != 429:
                        break
                except httpx.HTTPError as exc:
                    last_error = exc.__class__.__name__
                if attempt < self.max_attempts:
                    await asyncio.sleep(self.backoff_s * attempt)
        self.dead_letters.append(
            DeadLetter(payload=payload, error=last_error, attempts=attempts)
        )
        return ExportResult(
            ok=False,
            status_code=last_status,
            attempts=attempts,
            dead_lettered=True,
            detail=last_error,
        )

    def export_batch_sync(self, events: list[dict[str, Any]]) -> ExportResult:
        return asyncio.run(self.export_batch(events))
