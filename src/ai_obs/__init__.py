"""AI observability gateway: OpenTelemetry GenAI tracing, Langfuse, and Sentry adapters."""

from ai_obs.telemetry import PIIRedactingSpanProcessor, configure_telemetry

__all__ = ["PIIRedactingSpanProcessor", "configure_telemetry"]
__version__ = "0.1.0"
