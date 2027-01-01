from __future__ import annotations

from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.trace import StatusCode

from ai_obs.redaction import contains_pii, redact_mapping, redact_text
from ai_obs.telemetry import (
    ESTIMATED_COST_USD,
    GEN_AI_REQUEST_MODEL,
    GEN_AI_RESPONSE_FINISH_REASONS,
    GEN_AI_SYSTEM,
    GEN_AI_USAGE_INPUT_TOKENS,
    GEN_AI_USAGE_OUTPUT_TOKENS,
    LATENCY_MS,
    configure_telemetry,
    estimate_cost_usd,
    genai_inference_span,
    record_genai_outcome,
)


def test_redacts_email_keys_tokens_and_phones() -> None:
    raw = (
        "Contact jane.doe@example.com with Bearer abcdefghijklmnop "
        "and sk-live_1234567890 and AKIAIOSFODNN7EXAMPLE "
        "token=supersecretvalue phone 902-555-0148"
    )
    cleaned = redact_text(raw)
    assert "jane.doe@example.com" not in cleaned
    assert "abcdefghijklmnop" not in cleaned
    assert "sk-live_1234567890" not in cleaned
    assert "AKIAIOSFODNN7EXAMPLE" not in cleaned
    assert "supersecretvalue" not in cleaned
    assert "902-555-0148" not in cleaned
    assert "[REDACTED]" in cleaned
    assert contains_pii(raw)
    assert not contains_pii(cleaned)


def test_redacts_sensitive_attribute_keys() -> None:
    cleaned = redact_mapping(
        {
            "authorization": "Bearer abcdefghijklmnop",
            "note": "email me at ops@example.com",
            "nested": {"api_key": "sk-abcdefghijk"},
            "count": 3,
        }
    )
    assert cleaned["authorization"] == "[REDACTED]"
    assert "ops@example.com" not in str(cleaned["note"])
    assert cleaned["nested"]["api_key"] == "[REDACTED]"
    assert cleaned["count"] == 3


def test_genai_span_records_semantic_conventions_and_redacts_before_export() -> None:
    runtime = configure_telemetry(in_memory=True)
    tracer = runtime.tracer()
    prompt = "Summarize ticket for alex@example.com using sk-test_123456789"
    with genai_inference_span(
        tracer,
        system="local",
        model="local-observability-sim",
        prompt=prompt,
    ) as span:
        span.set_attribute("http.request.header.authorization", "Bearer abcdefghijklmnop")
        span.add_event("prompt.received", {"prompt": prompt})
        record_genai_outcome(
            span,
            model="local-observability-sim",
            input_tokens=12,
            output_tokens=20,
            finish_reasons=["stop"],
            latency_ms=14.5,
        )
    spans = runtime.finished_spans()
    assert len(spans) == 1
    attrs = dict(spans[0].attributes or {})
    assert attrs[GEN_AI_SYSTEM] == "local"
    assert attrs[GEN_AI_REQUEST_MODEL] == "local-observability-sim"
    assert attrs[GEN_AI_USAGE_INPUT_TOKENS] == 12
    assert attrs[GEN_AI_USAGE_OUTPUT_TOKENS] == 20
    assert list(attrs[GEN_AI_RESPONSE_FINISH_REASONS]) == ["stop"]
    assert attrs[LATENCY_MS] == 14.5
    assert attrs[ESTIMATED_COST_USD] == estimate_cost_usd("local-observability-sim", 12, 20)
    events = [(event.name, dict(event.attributes or {})) for event in spans[0].events]
    blob = str(attrs) + str(events)
    assert "alex@example.com" not in blob
    assert "sk-test_123456789" not in blob
    assert "abcdefghijklmnop" not in blob
    assert spans[0].status.status_code == StatusCode.OK
    recent = runtime.recent_traces()
    assert recent[0]["trace_id"]
    assert "alex@example.com" not in str(recent)
    runtime.shutdown()


def test_error_status_description_is_redacted() -> None:
    runtime = configure_telemetry(in_memory=True)
    tracer = runtime.tracer()
    with genai_inference_span(tracer, system="local", model="local-observability-sim") as span:
        record_genai_outcome(
            span,
            model="local-observability-sim",
            input_tokens=1,
            output_tokens=0,
            finish_reasons=["error"],
            latency_ms=3.0,
            error="upstream rejected token=leakedsecret99",
        )
    span = runtime.finished_spans()[0]
    assert span.status.status_code == StatusCode.ERROR
    assert span.status.description is not None
    assert "leakedsecret99" not in span.status.description
    runtime.shutdown()


def test_otlp_http_and_grpc_exporters_can_be_configured() -> None:
    http_runtime = configure_telemetry(
        in_memory=True,
        otlp_endpoint="http://127.0.0.1:4318",
        otlp_protocol="http/protobuf",
    )
    assert "otlp-http" in http_runtime.export_mode
    assert "memory" in http_runtime.export_mode
    http_runtime.shutdown()

    grpc_runtime = configure_telemetry(
        in_memory=False,
        otlp_endpoint="http://127.0.0.1:4317",
        otlp_protocol="grpc",
    )
    assert grpc_runtime.export_mode == "otlp-grpc"
    assert grpc_runtime.finished_spans() == ()
    grpc_runtime.shutdown()


def test_unknown_otlp_protocol_falls_back_to_http(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4318/v1/traces")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_PROTOCOL", "weird")
    runtime = configure_telemetry(in_memory=True)
    assert "otlp-http" in runtime.export_mode
    runtime.shutdown()


def test_cost_uses_default_price_for_unknown_model() -> None:
    known = estimate_cost_usd("gpt-4.1-mini", 1000, 1000)
    unknown = estimate_cost_usd("unknown-model", 1000, 1000)
    default = estimate_cost_usd("local-observability-sim", 1000, 1000)
    assert known > 0
    assert unknown == default


def test_span_export_result_enum_available() -> None:
    assert SpanExportResult.SUCCESS is not None
