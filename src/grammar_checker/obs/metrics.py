"""Prometheus metrics.

Cardinality rule: label values must come from small closed sets (route,
provider, category, status). Never use request IDs, hashes, or any text
derived from user content as a label.
"""

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

registry = CollectorRegistry()

HTTP_REQUESTS_TOTAL = Counter(
    "grammar_http_requests_total",
    "Total HTTP requests.",
    ["route", "method", "status"],
    registry=registry,
)
HTTP_REQUEST_LATENCY = Histogram(
    "grammar_http_request_latency_seconds",
    "HTTP request latency in seconds.",
    ["route", "method"],
    registry=registry,
)
PROVIDER_LATENCY = Histogram(
    "grammar_provider_latency_seconds",
    "Provider call latency in seconds.",
    ["provider", "outcome"],
    registry=registry,
)
PROVIDER_ERRORS_TOTAL = Counter(
    "grammar_provider_errors_total",
    "Provider errors by safe failure class.",
    ["provider", "failure_class"],
    registry=registry,
)
PROVIDER_FALLBACK_TOTAL = Counter(
    "grammar_provider_fallback_total",
    "Failovers from one provider to another.",
    ["from_provider", "to_provider"],
    registry=registry,
)
CIRCUIT_BREAKER_STATE = Gauge(
    "grammar_circuit_breaker_state",
    "Circuit breaker state: 0 closed, 1 half-open, 2 open.",
    ["provider"],
    registry=registry,
)
PROVIDER_CONFIGURED = Gauge(
    "grammar_provider_configured",
    "Whether a provider's credentials are configured: 1 yes, 0 no.",
    ["provider"],
    registry=registry,
)
INPUT_CHARS = Histogram(
    "grammar_input_chars",
    "Submitted text size in characters.",
    ["route"],
    buckets=(100, 500, 1000, 2500, 5000, 8000, 12000, float("inf")),
    registry=registry,
)
CORRECTIONS_TOTAL = Counter(
    "grammar_corrections_total",
    "Corrections produced, by category and review level.",
    ["category", "level"],
    registry=registry,
)
RATE_LIMIT_BLOCKED_TOTAL = Counter(
    "grammar_rate_limit_blocked_total",
    "Requests rejected by the rate limiter.",
    registry=registry,
)
FEEDBACK_TOTAL = Counter(
    "grammar_feedback_total",
    "Feedback submissions by action.",
    ["action"],
    registry=registry,
)
REDIS_ERRORS_TOTAL = Counter(
    "grammar_redis_errors_total",
    "Redis operation failures (rate limiter / breaker degraded mode).",
    ["component"],
    registry=registry,
)


def render_metrics() -> bytes:
    """Serialize the registry in Prometheus text exposition format."""
    return generate_latest(registry)
