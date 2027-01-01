from __future__ import annotations

import base64

import pytest

from ai_obs.langfuse_adapter import (
    LangfuseExporter,
    build_generation_event,
    build_ingestion_batch,
    build_score_event,
    build_trace_event,
)
from ai_obs.sentry_adapter import SentryBreadcrumbRecorder


def _events() -> list[dict]:
    trace_id = "a" * 32
    return [
        build_trace_event(
            trace_id=trace_id,
            name="ai-obs-infer",
            input_payload="hello alex@example.com",
            output_payload="done",
            metadata={"api_key": "sk-abcdefghijk"},
            user_id="user@example.com",
        ),
        build_generation_event(
            trace_id=trace_id,
            name="generation",
            model="local-observability-sim",
            input_payload="hello",
            output_payload="world",
            input_tokens=4,
            output_tokens=6,
            estimated_cost_usd=0.00001,
            finish_reason="stop",
            latency_ms=8.2,
        ),
        build_score_event(
            trace_id=trace_id,
            name="quality",
            value=0.94,
            comment="stable",
        ),
    ]


def test_langfuse_payload_shapes_and_redaction() -> None:
    batch = build_ingestion_batch(_events())
    types = [event["type"] for event in batch["batch"]]
    assert types == ["trace-create", "generation-create", "score-create"]
    trace_body = batch["batch"][0]["body"]
    assert "alex@example.com" not in str(trace_body)
    assert trace_body["metadata"]["api_key"] == "[REDACTED]"
    generation = batch["batch"][1]["body"]
    assert generation["usage"]["unit"] == "TOKENS"
    assert generation["usage"]["total"] == 10
    assert generation["costDetails"]["total"] == 0.00001
    assert batch["batch"][2]["body"]["value"] == 0.94


def test_rejects_unknown_langfuse_event_type() -> None:
    with pytest.raises(ValueError):
        build_ingestion_batch([{"type": "span-create", "body": {}}])


def test_langfuse_export_posts_to_mock_server(langfuse_server) -> None:  # type: ignore[no-untyped-def]
    exporter = LangfuseExporter(
        langfuse_server.base_url,
        "pk-test",
        "sk-test",
        backoff_s=0.0,
    )
    result = exporter.export_batch_sync(_events())
    assert result.ok
    assert result.status_code == 207
    assert result.attempts == 1
    assert len(langfuse_server.requests) == 1
    posted = langfuse_server.requests[0]
    assert posted["path"] == "/api/public/ingestion"
    expected = "Basic " + base64.b64encode(b"pk-test:sk-test").decode()
    assert posted["authorization"] == expected
    assert [item["type"] for item in posted["body"]["batch"]] == [
        "trace-create",
        "generation-create",
        "score-create",
    ]


def test_langfuse_retries_then_succeeds(langfuse_server) -> None:  # type: ignore[no-untyped-def]
    langfuse_server.fail_times = 2
    exporter = LangfuseExporter(
        langfuse_server.base_url,
        "pk-test",
        "sk-test",
        max_attempts=3,
        backoff_s=0.0,
    )
    result = exporter.export_batch_sync(_events())
    assert result.ok
    assert result.attempts == 3
    assert exporter.dead_letters == []


def test_langfuse_dead_letters_after_exhausted_retries(langfuse_server) -> None:  # type: ignore[no-untyped-def]
    langfuse_server.fail_times = 5
    exporter = LangfuseExporter(
        langfuse_server.base_url,
        "pk-test",
        "sk-test",
        max_attempts=3,
        backoff_s=0.0,
    )
    result = exporter.export_batch_sync(_events())
    assert not result.ok
    assert result.dead_lettered
    assert len(exporter.dead_letters) == 1
    assert exporter.dead_letters[0].attempts == 3


def test_langfuse_client_error_is_not_retried(langfuse_server) -> None:  # type: ignore[no-untyped-def]
    langfuse_server.fail_times = 3
    langfuse_server.status_on_fail = 401
    exporter = LangfuseExporter(
        langfuse_server.base_url,
        "pk-test",
        "sk-test",
        max_attempts=3,
        backoff_s=0.0,
    )
    result = exporter.export_batch_sync(_events())
    assert not result.ok
    assert result.attempts == 1
    assert result.status_code == 401
    assert result.dead_lettered


def test_langfuse_network_failure_dead_letters() -> None:
    exporter = LangfuseExporter(
        "http://127.0.0.1:1",
        "pk-test",
        "sk-test",
        max_attempts=2,
        backoff_s=0.0,
        timeout_s=0.2,
    )
    result = exporter.export_batch_sync(_events())
    assert not result.ok
    assert result.dead_lettered
    assert len(exporter.dead_letters) == 1


def test_sentry_breadcrumbs_and_error_event_are_correlated_and_redacted() -> None:
    recorder = SentryBreadcrumbRecorder()
    recorder.add(
        "prompt_guardrail_block",
        "blocked prompt from sam@example.com",
        trace_id="b" * 32,
        data={"authorization": "Bearer abcdefghijklmnop"},
    )
    recorder.add("upstream_timeout", "upstream timed out", trace_id="b" * 32)
    recorder.add("fallback_trigger", "fallback served", trace_id="b" * 32)
    event = recorder.capture_error(
        "pipeline failed for sam@example.com",
        trace_id="b" * 32,
        span_id="c" * 16,
        tags={"owner": "sam@example.com"},
        extra={"token": "secret-token-value"},
    )
    assert event["platform"] == "python"
    assert event["contexts"]["trace"]["trace_id"] == "b" * 32
    assert event["contexts"]["trace"]["span_id"] == "c" * 16
    categories = [item["category"] for item in event["breadcrumbs"]["values"]]
    assert categories == ["ai.guardrail", "ai.upstream", "ai.fallback"]
    blob = str(event)
    assert "sam@example.com" not in blob
    assert "abcdefghijklmnop" not in blob
    assert event["extra"]["token"] == "[REDACTED]"
    recorder.clear()
    assert recorder.breadcrumbs() == []
    assert recorder.events == []
