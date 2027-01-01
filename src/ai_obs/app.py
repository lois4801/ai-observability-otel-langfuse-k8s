"""Instrumented FastAPI AI gateway microservice."""

from __future__ import annotations

import os
from typing import Any, Literal

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ai_obs.langfuse_adapter import (
    LangfuseExporter,
    build_generation_event,
    build_score_event,
    build_trace_event,
)
from ai_obs.metrics import GatewayMetrics
from ai_obs.pipeline import GuardrailBlocked, UpstreamTimeout, run_inference
from ai_obs.sentry_adapter import SentryBreadcrumbRecorder
from ai_obs.telemetry import (
    TelemetryRuntime,
    configure_telemetry,
    genai_inference_span,
    monotonic_ms,
    record_genai_outcome,
)


class InferRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    model: str = Field(default="local-observability-sim", min_length=1, max_length=120)
    system: str = Field(default="local", min_length=1, max_length=80)
    simulate: Literal["ok", "timeout", "fallback"] = "ok"
    user_id: str | None = Field(default=None, max_length=200)


class GatewayState:
    def __init__(
        self,
        telemetry: TelemetryRuntime,
        metrics: GatewayMetrics,
        sentry: SentryBreadcrumbRecorder,
        langfuse: LangfuseExporter | None,
    ) -> None:
        self.telemetry = telemetry
        self.metrics = metrics
        self.sentry = sentry
        self.langfuse = langfuse
        self.ready = True


def _langfuse_from_env() -> LangfuseExporter | None:
    base_url = os.getenv("LANGFUSE_BASE_URL")
    if not base_url:
        return None
    return LangfuseExporter(
        base_url=base_url,
        public_key=os.getenv("LANGFUSE_PUBLIC_KEY", "pk-local"),
        secret_key=os.getenv("LANGFUSE_SECRET_KEY", "sk-local"),
    )


def create_app(
    *,
    telemetry: TelemetryRuntime | None = None,
    langfuse: LangfuseExporter | None = None,
    metrics: GatewayMetrics | None = None,
    sentry: SentryBreadcrumbRecorder | None = None,
) -> FastAPI:
    runtime = telemetry or configure_telemetry(in_memory=True)
    state = GatewayState(
        telemetry=runtime,
        metrics=metrics or GatewayMetrics(),
        sentry=sentry or SentryBreadcrumbRecorder(),
        langfuse=langfuse if langfuse is not None else _langfuse_from_env(),
    )
    app = FastAPI(
        title="AI Observability Gateway",
        version="0.1.0",
        description="GenAI inference gateway with OpenTelemetry, Langfuse, Sentry, and Prometheus.",
    )
    app.state.gateway = state

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> JSONResponse:
        if not state.ready:
            return JSONResponse({"status": "not_ready"}, status_code=503)
        return JSONResponse(
            {
                "status": "ready",
                "export_mode": state.telemetry.export_mode,
            }
        )

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        payload, content_type = state.metrics.render()
        return Response(content=payload, media_type=content_type)

    @app.get("/v1/traces/recent")
    def recent_traces(limit: int = 20) -> dict[str, Any]:
        bounded = max(1, min(limit, 100))
        return {"traces": state.telemetry.recent_traces(bounded)}

    @app.post("/v1/infer")
    async def infer(request: InferRequest) -> JSONResponse:
        tracer = state.telemetry.tracer()
        started = monotonic_ms()
        langfuse_status: dict[str, Any] = {"exported": False, "detail": "disabled"}

        with genai_inference_span(
            tracer,
            system=request.system,
            model=request.model,
            prompt=request.prompt,
        ) as span:
            context = span.get_span_context()
            trace_id = format(context.trace_id, "032x")
            span_id = format(context.span_id, "016x")
            try:
                outcome = run_inference(
                    request.prompt,
                    model=request.model,
                    simulate=request.simulate,
                )
            except GuardrailBlocked:
                latency_ms = monotonic_ms() - started
                record_genai_outcome(
                    span,
                    model=request.model,
                    input_tokens=0,
                    output_tokens=0,
                    finish_reasons=["content_filter"],
                    latency_ms=latency_ms,
                    error="prompt blocked by guardrail",
                )
                state.sentry.add(
                    "prompt_guardrail_block",
                    "Prompt blocked by guardrail",
                    trace_id=trace_id,
                    data={"model": request.model},
                )
                state.sentry.capture_error(
                    "Prompt blocked by guardrail",
                    trace_id=trace_id,
                    span_id=span_id,
                    level="warning",
                    tags={"outcome": "guardrail_block"},
                )
                state.metrics.guardrail_blocks.inc()
                state.metrics.requests.labels(status="guardrail_block", model=request.model).inc()
                return JSONResponse(
                    {
                        "status": "blocked",
                        "reason": "prompt_guardrail_block",
                        "trace_id": trace_id,
                    },
                    status_code=422,
                )
            except UpstreamTimeout:
                state.sentry.add(
                    "upstream_timeout",
                    "Upstream model timed out",
                    trace_id=trace_id,
                    data={"model": request.model},
                )
                try:
                    outcome = run_inference(
                        request.prompt,
                        model=request.model,
                        simulate="fallback",
                    )
                except Exception as exc:  # pragma: no cover - fallback is deterministic
                    latency_ms = monotonic_ms() - started
                    record_genai_outcome(
                        span,
                        model=request.model,
                        input_tokens=0,
                        output_tokens=0,
                        finish_reasons=["error"],
                        latency_ms=latency_ms,
                        error=str(exc),
                    )
                    state.sentry.capture_error(
                        "Fallback failed after upstream timeout",
                        trace_id=trace_id,
                        span_id=span_id,
                    )
                    return JSONResponse(
                        {"status": "error", "trace_id": trace_id},
                        status_code=504,
                    )
                state.sentry.add(
                    "fallback_trigger",
                    "Fallback completion served after upstream timeout",
                    trace_id=trace_id,
                    data={"model": outcome.model},
                )
                state.metrics.fallbacks.inc()

            if outcome.fallback and request.simulate == "fallback":
                state.sentry.add(
                    "fallback_trigger",
                    "Fallback completion requested",
                    trace_id=trace_id,
                    data={"model": outcome.model},
                )
                state.metrics.fallbacks.inc()

            latency_ms = monotonic_ms() - started
            recorded = record_genai_outcome(
                span,
                model=outcome.model,
                input_tokens=outcome.input_tokens,
                output_tokens=outcome.output_tokens,
                finish_reasons=[outcome.finish_reason],
                latency_ms=latency_ms,
            )
            span.set_attribute("ai_obs.fallback", outcome.fallback)

        if state.langfuse is not None:
            events = [
                build_trace_event(
                    trace_id=recorded.trace_id,
                    name="ai-obs-infer",
                    input_payload=outcome.redacted_prompt,
                    output_payload=outcome.output,
                    metadata={
                        "model": outcome.model,
                        "fallback": outcome.fallback,
                        "otel_trace_id": recorded.trace_id,
                    },
                    user_id=request.user_id,
                ),
                build_generation_event(
                    trace_id=recorded.trace_id,
                    name="generation",
                    model=outcome.model,
                    input_payload=outcome.redacted_prompt,
                    output_payload=outcome.output,
                    input_tokens=outcome.input_tokens,
                    output_tokens=outcome.output_tokens,
                    estimated_cost_usd=recorded.estimated_cost_usd,
                    finish_reason=outcome.finish_reason,
                    latency_ms=recorded.latency_ms,
                ),
                build_score_event(
                    trace_id=recorded.trace_id,
                    name="quality",
                    value=outcome.quality_score,
                    comment="deterministic local quality score",
                ),
            ]
            export = await state.langfuse.export_batch(events)
            langfuse_status = {
                "exported": export.ok,
                "detail": export.detail,
                "attempts": export.attempts,
                "dead_lettered": export.dead_lettered,
            }
            if not export.ok:
                state.metrics.langfuse_failures.inc()
                state.sentry.add(
                    "export_failure",
                    "Langfuse ingestion failed",
                    trace_id=recorded.trace_id,
                    data={"detail": export.detail},
                )

        status_label = "fallback" if outcome.fallback else "ok"
        state.metrics.observe_success(
            model=outcome.model,
            status=status_label,
            latency_seconds=recorded.latency_ms / 1000.0,
            input_tokens=outcome.input_tokens,
            output_tokens=outcome.output_tokens,
            cost_usd=recorded.estimated_cost_usd,
        )
        return JSONResponse(
            {
                "status": status_label,
                "trace_id": recorded.trace_id,
                "span_id": recorded.span_id,
                "model": outcome.model,
                "redacted_prompt": outcome.redacted_prompt,
                "output": outcome.output,
                "input_tokens": outcome.input_tokens,
                "output_tokens": outcome.output_tokens,
                "finish_reasons": [outcome.finish_reason],
                "latency_ms": round(recorded.latency_ms, 3),
                "estimated_cost_usd": recorded.estimated_cost_usd,
                "fallback": outcome.fallback,
                "quality_score": outcome.quality_score,
                "langfuse": langfuse_status,
            }
        )

    return app


app = create_app()
