"""OpenTelemetry GenAI tracing with PII-safe span processing."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from opentelemetry import trace
from opentelemetry.attributes import BoundedAttributes
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Span, Status, StatusCode

from ai_obs.redaction import redact_mapping, redact_text

GEN_AI_SYSTEM = "gen_ai.system"
GEN_AI_REQUEST_MODEL = "gen_ai.request.model"
GEN_AI_USAGE_INPUT_TOKENS = "gen_ai.usage.input_tokens"
GEN_AI_USAGE_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"
GEN_AI_RESPONSE_FINISH_REASONS = "gen_ai.response.finish_reasons"
GEN_AI_OPERATION_NAME = "gen_ai.operation.name"
LATENCY_MS = "ai_obs.latency_ms"
ESTIMATED_COST_USD = "ai_obs.estimated_cost_usd"

# Public list prices in USD per 1M tokens. Used only for estimated cost attributes.
MODEL_PRICES_PER_MILLION: dict[str, tuple[float, float]] = {
    "local-observability-sim": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
    "gemini-3.5-flash": (0.30, 2.50),
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate request cost from a small public price table."""
    input_price, output_price = MODEL_PRICES_PER_MILLION.get(
        model, MODEL_PRICES_PER_MILLION["local-observability-sim"]
    )
    cost = (input_tokens / 1_000_000) * input_price + (output_tokens / 1_000_000) * output_price
    return round(cost, 8)


def _redact_events(events: Sequence[Event]) -> tuple[Event, ...]:
    cleaned: list[Event] = []
    for event in events:
        attrs = redact_mapping(dict(event.attributes or {}))
        cleaned.append(
            Event(
                redact_text(event.name),
                attributes=attrs,
                timestamp=event.timestamp,
            )
        )
    return tuple(cleaned)


class PIIRedactingSpanProcessor(SpanProcessor):
    """Strip emails, API keys, and tokens from span attributes before export.

    Ended spans expose immutable attribute maps, so this processor replaces the
    internal attribute and event collections with redacted copies. Register it
    before any exporting processor so downstream exporters never see raw PII.
    """

    def on_start(self, span: Span, parent_context: Any | None = None) -> None:
        return None

    def on_end(self, span: ReadableSpan) -> None:
        attributes = dict(span.attributes or {})
        span._attributes = BoundedAttributes(  # noqa: SLF001 - SDK stores ended attributes privately
            attributes=redact_mapping(attributes),
            immutable=True,
        )
        span._events = _redact_events(tuple(span.events or ()))  # noqa: SLF001
        if span.status.description:
            span._status = Status(  # noqa: SLF001
                span.status.status_code,
                redact_text(span.status.description),
            )
        span._name = redact_text(span.name)  # noqa: SLF001

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


def _otlp_exporter(endpoint: str, protocol: str) -> SpanExporter:
    if protocol == "grpc":
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
            OTLPSpanExporter as GrpcExporter,
        )

        return GrpcExporter(endpoint=endpoint)
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
        OTLPSpanExporter as HttpExporter,
    )

    target = endpoint.rstrip("/")
    if not target.endswith("/v1/traces"):
        target = f"{target}/v1/traces"
    return HttpExporter(endpoint=target)


@dataclass
class TelemetryRuntime:
    """Configured tracer provider plus optional in-memory capture."""

    provider: TracerProvider
    memory_exporter: InMemorySpanExporter | None = None
    export_mode: str = "memory"
    processors: list[SpanProcessor] = field(default_factory=list)

    def tracer(self, name: str = "ai_obs") -> trace.Tracer:
        return self.provider.get_tracer(name)

    def finished_spans(self) -> tuple[ReadableSpan, ...]:
        if self.memory_exporter is None:
            return ()
        return tuple(self.memory_exporter.get_finished_spans())

    def recent_traces(self, limit: int = 20) -> list[dict[str, Any]]:
        spans = list(self.finished_spans())[-limit:]
        payload: list[dict[str, Any]] = []
        for span in reversed(spans):
            context = span.get_span_context()
            payload.append(
                {
                    "name": span.name,
                    "trace_id": format(context.trace_id, "032x") if context else None,
                    "span_id": format(context.span_id, "016x") if context else None,
                    "attributes": dict(span.attributes or {}),
                    "status": span.status.status_code.name,
                    "start_time_unix_nano": span.start_time,
                    "end_time_unix_nano": span.end_time,
                }
            )
        return payload

    def shutdown(self) -> None:
        self.provider.shutdown()


def configure_telemetry(
    *,
    service_name: str = "ai-obs-gateway",
    in_memory: bool = True,
    otlp_endpoint: str | None = None,
    otlp_protocol: str | None = None,
) -> TelemetryRuntime:
    """Build a tracer provider with PII redaction and the requested exporters.

    ``OTEL_EXPORTER_OTLP_ENDPOINT`` enables OTLP export. Protocol defaults to
    HTTP and switches to gRPC when ``OTEL_EXPORTER_OTLP_PROTOCOL=grpc``.
    In-memory capture stays available for deterministic verification.
    """
    endpoint = (
        otlp_endpoint
        if otlp_endpoint is not None
        else os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    )
    protocol = (
        otlp_protocol
        or os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL")
        or "http/protobuf"
    ).lower()
    if protocol in {"http", "http/protobuf", "http/json"}:
        protocol_name = "http"
    elif protocol == "grpc":
        protocol_name = "grpc"
    else:
        protocol_name = "http"

    resource = Resource.create(
        {
            "service.name": service_name,
            "service.version": "0.1.0",
            "telemetry.sdk.language": "python",
        }
    )
    provider = TracerProvider(resource=resource)
    redactor = PIIRedactingSpanProcessor()
    provider.add_span_processor(redactor)
    processors: list[SpanProcessor] = [redactor]

    memory: InMemorySpanExporter | None = None
    modes: list[str] = []
    if in_memory:
        memory = InMemorySpanExporter()
        memory_processor = SimpleSpanProcessor(memory)
        provider.add_span_processor(memory_processor)
        processors.append(memory_processor)
        modes.append("memory")

    if endpoint:
        exporter = _otlp_exporter(endpoint, protocol_name)
        batch = BatchSpanProcessor(exporter)
        provider.add_span_processor(batch)
        processors.append(batch)
        modes.append(f"otlp-{protocol_name}")

    return TelemetryRuntime(
        provider=provider,
        memory_exporter=memory,
        export_mode="+".join(modes) or "none",
        processors=processors,
    )


@dataclass
class GenAISpanResult:
    trace_id: str
    span_id: str
    latency_ms: float
    estimated_cost_usd: float


@contextmanager
def genai_inference_span(
    tracer: trace.Tracer,
    *,
    system: str,
    model: str,
    operation: str = "chat",
    prompt: str | None = None,
) -> Iterator[Span]:
    """Open a client span named for the GenAI operation."""
    with tracer.start_as_current_span(
        f"{operation} {model}",
        kind=trace.SpanKind.CLIENT,
    ) as span:
        span.set_attribute(GEN_AI_SYSTEM, system)
        span.set_attribute(GEN_AI_REQUEST_MODEL, model)
        span.set_attribute(GEN_AI_OPERATION_NAME, operation)
        if prompt is not None:
            span.set_attribute("gen_ai.prompt", prompt)
        yield span


def record_genai_outcome(
    span: Span,
    *,
    model: str,
    input_tokens: int,
    output_tokens: int,
    finish_reasons: Sequence[str],
    latency_ms: float,
    error: str | None = None,
) -> GenAISpanResult:
    """Attach GenAI semantic-convention attributes and cost/latency measurements."""
    cost = estimate_cost_usd(model, input_tokens, output_tokens)
    span.set_attribute(GEN_AI_USAGE_INPUT_TOKENS, int(input_tokens))
    span.set_attribute(GEN_AI_USAGE_OUTPUT_TOKENS, int(output_tokens))
    span.set_attribute(GEN_AI_RESPONSE_FINISH_REASONS, list(finish_reasons))
    span.set_attribute(LATENCY_MS, float(latency_ms))
    span.set_attribute(ESTIMATED_COST_USD, float(cost))
    if error:
        span.set_status(Status(StatusCode.ERROR, error))
        span.record_exception(Exception(error))
    else:
        span.set_status(Status(StatusCode.OK))
    context = span.get_span_context()
    return GenAISpanResult(
        trace_id=format(context.trace_id, "032x"),
        span_id=format(context.span_id, "016x"),
        latency_ms=latency_ms,
        estimated_cost_usd=cost,
    )


def monotonic_ms() -> float:
    return time.perf_counter() * 1000.0


def span_attributes(span: ReadableSpan) -> Mapping[str, Any]:
    return dict(span.attributes or {})
