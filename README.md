<div align="center">

<img src="assets/hero-banner.svg" alt="ai-observability-otel-langfuse-k8s — Deep Abyssal Ink & Bioluminescent Cyan" width="1000">

<br/>

[![CI](https://github.com/lois4801/ai-observability-otel-langfuse-k8s/actions/workflows/ci.yml/badge.svg?style=flat-square)](https://github.com/lois4801/ai-observability-otel-langfuse-k8s/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-06131C?style=flat-square&labelColor=22D3EE)
![Dependencies](https://img.shields.io/badge/dependencies-FastAPI%20%2B%20OTel-1E293B?style=flat-square)
![Tests](https://img.shields.io/badge/tests-31%20passing-10B981?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-334155?style=flat-square)

<p><strong>AI Observability: OTel, Langfuse & K8s</strong> — Production-grade OpenTelemetry tracing, Prometheus metrics, PII-safe span redaction, Langfuse & Sentry adapters, and Kubernetes manifests.</p>

</div>

---

## 1. Architecture & Workflow Visuals

### Visual 1: Architecture

<div align="center">
  <img src="docs/architecture.gif" alt="ai-observability-otel-langfuse-k8s — Architecture" width="940">
</div>

**What this visual shows and why it matters:** Illustrates an incoming AI request traced end-to-end through FastAPI, scrubbed by the PII Redaction layer, and fanned out simultaneously to OpenTelemetry, Prometheus, Langfuse, and Sentry inside Kubernetes.

---

## 2. Why This Matters

Debugging multi-step LLM pipelines in production requires correlated traces, token/cost metrics, and error capture without ever leaking customer PII into observability backends. This repository combines FastAPI instrumentation, PII span scrubbing, Langfuse/Sentry adapters, Prometheus counters, and validated Kubernetes deployment manifests.

---

## 3. Module & Capability Matrix

| Module | Core Primitives | Guarantees & Failure Modes Handled |
| --- | --- | --- |
| `telemetry.py / metrics.py` | OTel span pipeline & Prometheus metrics | Structured trace propagation, latency histograms, and token/cost counters |
| `redaction.py` | Pre-export PII scrubber | Strips sensitive identifiers from prompts and span attributes before telemetry export |
| `langfuse_adapter.py / sentry_adapter.py` | Langfuse & Sentry bridges | Graceful local-fallback adapters for LLM trace scoring and exception capture |
| `app.py / pipeline.py` | FastAPI service & instrumented workflow | End-to-end traced inference pipeline with health and metrics endpoints |

---

## 4. Quickstart & Runnable Walkthrough

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
pytest -q
```

---

## Multi-Language Implementations (TypeScript, Go, Java, C, C# / .NET 8 & SQLite SQL)

Alongside the primary Python package in `src/`, this repository includes native, zero-dependency domain implementations of **OTel LLM Trace, Token-Cost & SLO Burn-Rate Engine** under `implementations/` so engineering teams can adopt or benchmark the same core logic across polyglot stacks:

| Language / Runtime | Directory | Run / Verification Command |
| :--- | :--- | :--- |
| **TypeScript (Node 24)** | `implementations/typescript/` | `node --test implementations/typescript/index.test.ts` |
| **Go (1.21+)** | `implementations/go/` | `cd implementations/go && go test -v ./...` |
| **Java (21 LTS)** | `implementations/java/` | `cd implementations/java && javac CoreEngine.java CoreEngineTest.java && java CoreEngineTest` |
| **C (C11 / GCC)** | `implementations/c/` | `gcc -std=c11 -Wall -Wextra -Werror implementations/c/core.c implementations/c/test_core.c -lm -o /tmp/test_core && /tmp/test_core` |
| **C# / .NET 8 (xUnit)** | `implementations/csharp/` | `dotnet test implementations/csharp/CoreEngine.csproj` |
| **SQLite SQL** | `implementations/sql/` | `python3 -c "import sqlite3; c=sqlite3.connect(':memory:'); c.executescript(open('implementations/sql/schema.sql').read()); print('SQLite schema & seed OK')"` |

---

## 5. Verification & Quality Summary

| Check | Status | Details |
| --- | --- | --- |
| Automated Test Suite | Passing (`31` tests) | Covers core paths, boundary conditions, failure/recovery, adversarial inputs, and CLI smoke tests |
| Visual Identity | Bespoke Luxury Theme | `Deep Abyssal Ink & Bioluminescent Cyan` animated SVG hero (`assets/hero-banner.svg`) + animated workflow visual(s) |
| Runtime Footprint | `FastAPI + OTel` | Deterministic, local-first execution with reproducible seeds |
| Security & IP Hygiene | Verified (`0` leaks) | Zero secrets, zero private URLs, zero external credentials — see [`SECURITY.md`](SECURITY.md) |

---

## 6. Security & Scope Boundary

This repository is strictly a **standalone, synthetic open-source reference kit** designed for reproducible engineering verification, architecture evaluation, and CI testing. It contains **no production credentials, no private endpoints, and no proprietary application internals**. See [`SECURITY.md`](SECURITY.md) for responsible disclosure guidelines and [`LICENSE`](LICENSE) for MIT licensing terms.
