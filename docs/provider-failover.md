# Provider failover

## Providers

| Role | Provider | Model | API |
| --- | --- | --- | --- |
| Primary | OpenAI | `gpt-5.6-luna` (configurable) | official SDK, **Responses API**, Structured Outputs, `store=false` |
| Backup | Google Gemini | `gemini-3.5-flash-lite` (configurable) | official `google-genai` SDK |
| Deterministic (offline) | `test` | `deterministic-test-model` | in-process, no network |

`PROVIDER_MODE=test` swaps the LLM providers for the deterministic one. It
runs the full production pipeline (segmentation, guards, diff, IDs) with
scripted corrections so CI, evals, and local smoke tests need no credentials.

## Router behavior (`providers/router.py`)

Providers are tried in priority order. A provider is skipped when it is
unconfigured or its circuit is open. Each provider gets up to
`PROVIDER_MAX_ATTEMPTS` (default 2) in-provider attempts before the router
moves on.

### Retryable vs non-retryable failures

| Failure class | Retry same provider | Route to backup |
| --- | --- | --- |
| Timeout (`OPENAI_TIMEOUT_SECONDS` / `GEMINI_TIMEOUT_SECONDS`) | yes | yes |
| Transient connection error | yes | yes |
| HTTP 429 (rate limited) | yes, after bounded backoff | yes |
| HTTP 5xx | yes | yes |
| Structured-output validation failure | one in-provider retry | yes |
| Auth/config error (401, missing key, bad project) | **no** | yes |

Non-retryable auth failures still route to the backup — users stay online —
but they never re-hit the same provider and they surface in
`grammar_provider_configured` health.

### Backoff

Between same-provider attempts: `0.25s` base with up to `0.15s` jitter,
bounded by the attempt count. No exponential blowup; a check must stay
latency-bounded.

## Circuit breaker (`providers/circuit_breaker.py`)

State machine per provider, backed by Redis (keys survive process restarts
and are shared across workers):

- **closed** — normal operation. After
  `CIRCUIT_BREAKER_FAILURE_THRESHOLD` (default 5) consecutive failures the
  circuit opens.
- **open** — calls are refused immediately (`circuit_open` is recorded as
  the failure class and the router moves to the backup) for
  `CIRCUIT_BREAKER_COOLDOWN_SECONDS` (default 30).
- **half-open** — after the cooldown, one probe request is allowed through.
  Success closes the circuit; failure reopens it.

Redis being down never fails a check: the breaker degrades to per-process
memory so the API keeps serving.

## When everything fails

If no provider produces a valid result, the router raises
`AllProvidersFailedError`, which the API maps to:

```json
{"error": {"code": "PROVIDER_UNAVAILABLE", "message": "The grammar service is temporarily unavailable.", "retryable": true, ...}}
```

HTTP `503`, `Retry-After` set. The message is static; SDK exception text,
model output, and attempt details never reach the client (attempt metadata
lives in structured logs and Prometheus counters only).

## Observability

- `grammar_provider_latency_seconds{provider, outcome}` — attempt latency histogram
- `grammar_provider_errors_total{provider, failure_class}` — safe failure classes
- `grammar_provider_fallback_total{from_provider, to_provider}` — failovers
- `grammar_circuit_breaker_state{provider}` — 0 closed, 1 half-open, 2 open
- `grammar_provider_configured{provider}` — configuration gauge (readiness)
- Structured log events: `grammar.provider.fallback`,
  `grammar.provider.circuit_open` — failure classes only, never raw
  responses.
