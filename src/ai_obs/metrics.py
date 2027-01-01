"""Prometheus metrics for the instrumented AI gateway."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST


class GatewayMetrics:
    """Isolated registry so tests and process reloads do not collide."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "ai_obs_infer_requests_total",
            "Inference requests by outcome and model.",
            ["status", "model"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "ai_obs_infer_latency_seconds",
            "Inference latency in seconds.",
            ["model"],
            registry=self.registry,
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5),
        )
        self.tokens = Counter(
            "ai_obs_tokens_total",
            "Tokens processed by direction.",
            ["direction"],
            registry=self.registry,
        )
        self.cost = Counter(
            "ai_obs_estimated_cost_usd_total",
            "Estimated inference cost in USD.",
            registry=self.registry,
        )
        self.guardrail_blocks = Counter(
            "ai_obs_guardrail_blocks_total",
            "Prompts blocked by the local guardrail.",
            registry=self.registry,
        )
        self.fallbacks = Counter(
            "ai_obs_fallback_triggers_total",
            "Inference requests served by the fallback path.",
            registry=self.registry,
        )
        self.langfuse_failures = Counter(
            "ai_obs_langfuse_export_failures_total",
            "Langfuse ingestion batches moved to the dead-letter queue.",
            registry=self.registry,
        )

    def observe_success(
        self,
        *,
        model: str,
        status: str,
        latency_seconds: float,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
    ) -> None:
        self.requests.labels(status=status, model=model).inc()
        self.latency.labels(model=model).observe(latency_seconds)
        self.tokens.labels(direction="input").inc(input_tokens)
        self.tokens.labels(direction="output").inc(output_tokens)
        self.cost.inc(cost_usd)

    def render(self) -> tuple[bytes, str]:
        return generate_latest(self.registry), CONTENT_TYPE_LATEST
