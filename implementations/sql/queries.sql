-- Retrieval & Agent Telemetry Queries (ai-observability-otel-langfuse-k8s)
SELECT trace_span_id, rrf_score, tokens_used
FROM llm_otel_observations
WHERE step_allowed = 1
ORDER BY rrf_score DESC;

SELECT SUM(tokens_used) AS total_tokens, ROUND(SUM(cost_usd), 6) AS total_cost_usd
FROM llm_otel_observations;

SELECT step_allowed, COUNT(*) AS step_count
FROM llm_otel_observations
GROUP BY step_allowed;
