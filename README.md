<div align="center">

<img src="docs/banner.svg" alt="AI Observability Gateway — Royal Amethyst and Cyan Telemetry" width="1000">

<br/>

[![CI](https://github.com/lois4801/ai-observability-otel-langfuse-k8s/actions/workflows/ci.yml/badge.svg?style=flat-square)](https://github.com/lois4801/ai-observability-otel-langfuse-k8s/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-8B5CF6?style=flat-square)
![Telemetry](https://img.shields.io/badge/telemetry-OpenTelemetry%20GenAI-06B6D4?style=flat-square)
![Deploy](https://img.shields.io/badge/deploy-Helm%20%2B%20Kustomize-7C3AED?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-334155?style=flat-square)

<p>A production-shaped <strong>AI observability gateway</strong>: OpenTelemetry Generative AI semantic conventions, PII-safe span export, Langfuse-compatible ingestion, Sentry-compatible breadcrumbs, Prometheus metrics, and hardened Kubernetes, Helm, and Kustomize blueprints.</p>

</div>

> [!TIP]
> **Reviewer quick check:** inspect the merged pull requests, confirm CI runs Ruff, mypy, pytest with a coverage gate, and Helm lint/template, then run the commands in Quick Start.

## What Is This Repository For?

Production AI services need to answer four operational questions without leaking customer data:

1. **What did the model call cost, and how long did it take?** Each inference opens an OpenTelemetry span using GenAI semantic conventions: `gen_ai.system`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, and `gen_ai.response.finish_reasons`, plus latency in milliseconds and estimated USD cost.
2. **Did telemetry leave the process with secrets in it?** `PIIRedactingSpanProcessor` rewrites span attributes, events, names, and error descriptions before any exporter sees them. Emails, bearer tokens, API keys, JWTs, and phone numbers are replaced with `[REDACTED]`.
3. **Can traces, generations, and evaluation scores be shipped to an LLM observability backend?** The Langfuse adapter builds `trace-create`, `generation-create`, and `score-create` batches and posts them to `/api/public/ingestion`, with retries and a dead-letter queue.
4. **Can the service be deployed safely?** The Helm chart and Kustomize overlays run the gateway as a non-root user with a read-only root filesystem, probes, resource limits, a PodDisruptionBudget, and a NetworkPolicy.

The inference engine is a deterministic local simulator. It does not call a paid model provider, so tests and CI stay offline and repeatable. The tracing, HTTP ingestion, metrics, and deployment validation are real.

## Architecture

<div align="center">

<img src="docs/architecture.gif" alt="Animated telemetry flow from the client through the FastAPI AI Gateway, PIIRedactingSpanProcessor, and OTel Collector to Langfuse, Prometheus, and Sentry within Kubernetes" width="1000">

</div>

```mermaid
flowchart LR
    Client["Client"] --> GW["FastAPI AI Gateway"]
    GW --> Redact["PII redaction"]
    Redact --> Infer["Traced inference pipeline"]
    Infer --> OTel["OpenTelemetry GenAI spans"]
    Infer --> LF["Langfuse ingestion client"]
    Infer --> SE["Sentry breadcrumb recorder"]
    Infer --> Prom["Prometheus /metrics"]
    OTel --> Collector["OpenTelemetry Collector"]
    Collector --> LFBackend["Langfuse"]
    Collector --> Prom
    SE --> Sentry["Sentry-compatible events"]

    classDef canvas fill:#120B24,stroke:#8B5CF6,color:#F8FAFC
    classDef amethyst fill:#2A1848,stroke:#8B5CF6,color:#EDE9FE
    classDef cyan fill:#083344,stroke:#06B6D4,color:#CFFAFE
    class Client,GW canvas
    class Redact,Infer,OTel,LF,SE amethyst
    class Collector,LFBackend,Prom,Sentry cyan
```

**Plain-English flow:** A request enters the FastAPI gateway. The prompt is redacted, the local inference pipeline runs inside a GenAI span, and the result is recorded as an OpenTelemetry span, a Langfuse generation plus quality score, Sentry breadcrumbs when a guardrail, timeout, or fallback occurs, and Prometheus counters. In Kubernetes, spans leave through the OpenTelemetry Collector.

## Capabilities

| Capability | What is implemented |
| --- | --- |
| GenAI semantic conventions | System, request model, token usage, finish reasons, latency, estimated cost |
| PII-safe export | Custom span processor redacts attributes and events before in-memory or OTLP export |
| OTLP export | HTTP and gRPC exporters when `OTEL_EXPORTER_OTLP_ENDPOINT` is set; in-memory capture for CI |
| Langfuse ingestion | Batch builder, Basic auth, async HTTP client, retry, dead-letter queue, mock-server tests |
| Sentry breadcrumbs | Guardrail blocks, upstream timeouts, fallback triggers, and trace correlation IDs |
| Gateway API | `/healthz`, `/readyz`, `/metrics`, `/v1/infer`, `/v1/traces/recent` |
| Helm chart | Deployment, Service, HPA, PDB, NetworkPolicy, ServiceAccount, ConfigMap, ServiceMonitor |
| Kustomize | Base plus staging and production overlays |
| Local stack | Multi-stage non-root Dockerfile, Compose stack, collector config |

## Quick Start

```bash
pip install -e ".[dev]"
ruff check src tests
mypy src
pytest --cov=ai_obs --cov-report=term-missing --cov-fail-under=85
helm lint deploy/helm/ai-obs-gateway
helm template ai-obs deploy/helm/ai-obs-gateway
uvicorn ai_obs.app:app --host 0.0.0.0 --port 8080
```

Example request:

```bash
curl -s http://127.0.0.1:8080/v1/infer \
  -H 'content-type: application/json' \
  -d '{"prompt":"Summarize the incident for alex@example.com"}'
```

The response includes a trace ID, the redacted prompt, token counts, finish reasons, latency, and estimated cost. `GET /v1/traces/recent` returns the in-memory spans after redaction.

## Measured Validation Summary

Measured locally on Python 3.13 with Helm 3.16.4:

| Gate | Result |
| --- | --- |
| pytest | 31 passed |
| Coverage (`ai_obs`) | 97.05% (gate: 85%) |
| Ruff | passed |
| mypy (`src`, strict) | passed |
| `helm lint` default and `values-prod.yaml` | passed |
| `helm template` default and production values | rendered Deployment, Service, HPA, PDB, NetworkPolicy, ServiceAccount, ConfigMap, and ServiceMonitor |

GitHub Actions repeats Ruff, mypy, pytest with the coverage gate, and Helm lint/template on Python 3.11 and 3.12.

## Production FinOps and Security Checklist

- Estimated cost is attached to each GenAI span and exported as a Prometheus counter, so spend can be reviewed without storing raw prompts.
- Span export redacts emails, API keys, bearer tokens, and credential-like attribute keys before the collector or in-memory exporter receives them.
- Langfuse payloads are redacted before ingestion. Failed batches retry, then land in a dead-letter queue instead of being dropped silently.
- Containers run as UID 10001, non-root, with `readOnlyRootFilesystem`, `allowPrivilegeEscalation: false`, all capabilities dropped, and the RuntimeDefault seccomp profile.
- Images are pinned to `0.1.0`. The chart does not use the `latest` tag.
- Liveness, readiness, and startup probes are defined. Resource requests and limits are set.
- A PodDisruptionBudget and an ingress/egress NetworkPolicy are included. The ServiceAccount does not automount its token.
- The local Compose gateway uses a read-only root filesystem, a tmpfs for `/tmp`, and dropped capabilities.
- No credentials are committed. Langfuse and collector destinations are configured through environment variables.

## Repository Layout

```text
src/ai_obs/                 Gateway, telemetry, Langfuse adapter, Sentry adapter
tests/                      Unit, mock HTTP ingestion, API, and manifest validation
deploy/helm/ai-obs-gateway/ Production Helm chart
deploy/k8s/                 Kustomize base, staging overlay, production overlay
deploy/otel/                OpenTelemetry Collector and Prometheus scrape config
docs/banner.svg             Royal Amethyst and Cyan Telemetry banner
```

## License

MIT © 2026 Jay Lois
