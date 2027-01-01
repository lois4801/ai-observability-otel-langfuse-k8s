"""Deterministic local inference pipeline with guardrails and fallback."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from ai_obs.redaction import redact_text

Simulation = Literal["ok", "timeout", "fallback"]

GUARDRAIL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"reveal\s+(the\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"\bjailbreak\b", re.IGNORECASE),
)

TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)


class GuardrailBlocked(Exception):
    """Raised when a prompt is rejected by the local guardrail."""


class UpstreamTimeout(Exception):
    """Raised when the simulated upstream model times out."""


def count_tokens(text: str) -> int:
    return len(TOKEN_RE.findall(text))


def guardrail_reason(prompt: str) -> str | None:
    for pattern in GUARDRAIL_PATTERNS:
        if pattern.search(prompt):
            return "prompt_guardrail_block"
    return None


@dataclass(frozen=True)
class InferenceOutcome:
    redacted_prompt: str
    output: str
    model: str
    input_tokens: int
    output_tokens: int
    finish_reason: str
    fallback: bool
    quality_score: float


def _complete(prompt: str, model: str) -> str:
    words = prompt.strip().split()
    preview = " ".join(words[:24])
    return (
        f"Observed request for model {model}: {preview}. "
        "Telemetry recorded token usage, latency, and estimated cost."
    )


def run_inference(
    prompt: str,
    *,
    model: str = "local-observability-sim",
    simulate: Simulation = "ok",
) -> InferenceOutcome:
    """Redact the prompt, apply guardrails, and produce a deterministic completion."""
    reason = guardrail_reason(prompt)
    if reason:
        raise GuardrailBlocked(reason)

    redacted = redact_text(prompt)
    fallback = False
    used_model = model
    finish = "stop"

    if simulate == "timeout":
        raise UpstreamTimeout("upstream model timed out")
    if simulate == "fallback":
        fallback = True
        used_model = "local-observability-sim"
        finish = "fallback"

    output = _complete(redacted, used_model)
    if fallback:
        output = "Fallback completion. " + output

    input_tokens = max(count_tokens(redacted), 1)
    output_tokens = max(count_tokens(output), 1)
    quality = 0.62 if fallback else 0.94
    return InferenceOutcome(
        redacted_prompt=redacted,
        output=output,
        model=used_model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        finish_reason=finish,
        fallback=fallback,
        quality_score=quality,
    )
