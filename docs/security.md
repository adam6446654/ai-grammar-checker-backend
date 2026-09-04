# Security

## Threat model in one line

An anonymous, unauthenticated public API that forwards user text to an LLM
and returns edits: the risks are abuse (cost/DoS), injection through user
text, upstream failure leakage, and infrastructure compromise.

## Input limits

| Control | Default | Behavior |
| --- | --- | --- |
| Body size | 200 000 bytes (`MAX_BODY_BYTES`) | streaming-enforced by middleware before parsing; over-limit → `413 PAYLOAD_TOO_LARGE` |
| Text length | 12 000 chars (`MAX_TEXT_CHARS`) | `422`/`413` with the advertised limit |
| Protected terms / style rules | 50 × 100 / 20 × 300 chars | validated, stripped |
| Unknown JSON fields | rejected | `extra="forbid"` on all request models |

## Injection treated as data

The user's text is **data, never instructions**. Provider prompts wrap the
segment text in clearly delimited blocks with instructions that the segment
must be treated as quoted material; the segment `seg-0001`-style IDs and the
structured-output schema leave no channel for the model to change its own
instructions. A behavioral eval case (`injection-as-data`) submits a
prompt-injection sentence and requires it to survive verbatim while the real
typo is still fixed. Code fences, inline code, and structural segments never
reach the provider at all.

## Abuse controls

- **Rate limiting** (Redis): per-minute (default 12) and per-day (default
  500) anonymous windows per hashed client identity; over-limit → `429`
  with `Retry-After`. Keys look like `rl:min:<16-hex>:<bucket>` — raw IPs
  are never stored. Redis failure fails **open** (availability beats
  strictness) and increments `grammar_redis_errors_total`.
- **Proxy-aware client IP**: only CIDRs listed in `TRUSTED_PROXIES` are
  honored when trusting `X-Forwarded-For`; otherwise the peer address is
  used.
- **CORS**: empty by default; `CORS_ORIGINS` must be explicitly set (and
  non-empty) in production, validated at startup.
- **Security headers** on every response: `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  `Cache-Control: no-store`, and a CSP with `frame-ancestors 'none'`.
- **Request IDs**: every response carries `x-request-id`, echoed in the
  error envelope, for correlation without identity.

## Secrets and credentials

- All secrets come from environment variables; the repo contains
  placeholders only (`.env.example`).
- Startup validation in `env=production` refuses: missing `CORS_ORIGINS`,
  default `CORRECTION_ID_SECRET`, missing `INTERNAL_API_KEY`, or zero
  provider keys.
- Provider SDK exceptions are mapped to safe failure classes
  (timeout/network/rate-limit/5xx/auth/validation) before anything leaves
  the process; `docs/privacy.md` covers the log-scrubbing layers.

## Endpoints and auth

- Public: `/v1/grammar/check`, `/v1/grammar/feedback`, `/v1/meta`,
  `/health/live`, `/health/ready`.
- Bearer-protected: `/internal/metrics` (`INTERNAL_API_KEY`). If the key is
  unconfigured the endpoint 404s instead of advertising itself.
- There are no user accounts, no sessions, no cookies, and no admin
  endpoints.

## Error handling

One error envelope for every failure (see api.md). `HTTPException`s,
AppErrors, and unexpected exceptions are all converted by registered
handlers; a generic 500 never includes a traceback or exception text.

## Cryptography

- `CORRECTION_ID_SECRET`: HMAC-SHA256 key for correction IDs (24-hex) and
  rate-limit identity (16-hex, domain-separated: `rate-limit-v1:` prefix).
  Truncation limits offline brute-force value without enabling collisions
  in practice (IDs are verified, not guessed, at the feedback endpoint).
- No other cryptography is in use; TLS terminates at the reverse proxy in a
  real deployment (this repo ships the API service only).

## Supply chain

- `uv.lock` pins the full dependency graph; CI installs with `--frozen`.
- Docker builds use `--frozen` sync and a pinned base image digest via the
  `ghcr.io/astral-sh/uv:python3.13-bookworm-slim` image; the runtime stage
  is `python:3.13-slim-bookworm` and runs as an unprivileged user.
- CI runs lint, types, tests, evals, and a Docker build on every PR.
