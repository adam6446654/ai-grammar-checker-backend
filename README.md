# neenja-ai-grammar-checker-backend

Free AI grammar checker backend. The product promise is simple: **"Fix my
grammar without rewriting me."** Conservative, minimal corrections that
preserve the author's voice — never a silent rewrite.

> **Repository boundary.** This project is completely separate from
> `HADO564/neenja-ai-tools`, which was used as reference material only.
> Nothing from that repository is included here, and no file, branch, pull
> request, workflow, setting, or commit of `neenja-ai-tools` was modified to
> build this service.

## What it does

- `POST /v1/grammar/check` — returns every correction for the submitted text
  with exact character offsets, category, review level, and explanation.
  No results are withheld behind a paywall and no fabricated "premium"
  errors or confidence percentages exist.
- `POST /v1/grammar/feedback` — anonymous accept/reject/ignore signals for a
  correction ID (metadata only; never the document).
- `GET /v1/meta` — capabilities, categories, modes, dialects, limits.
- `GET /health/live` and `GET /health/ready` — liveness (process) and
  readiness (database, Redis, provider configuration; no paid LLM calls).
- `GET /internal/metrics` — Prometheus metrics, bearer-protected.

## Design guarantees

- **Backend-owned offsets.** The LLM never supplies character offsets. The
  backend segments the text with stable IDs (`seg-0001`, …), the model
  returns corrected text per segment, and the backend computes diffs and
  offsets deterministically.
- **Protected spans.** Code, URLs, emails, paths, environment variables,
  template placeholders, hashes, and user-declared terms are detected by
  deterministic code and can never be edited — the model is never trusted
  to protect them by itself.
- **Meaning Guard.** Edits touching numbers, dates, prices, percentages,
  negation, modality, or comparisons are never silently labelled `safe`.
- **VoiceLock.** Contractions, slang, casual markers, profanity, emoji, and
  intentional capitalization survive; `grammar_only` drops rewrites that
  destroy voice traits, other guarded modes demote them to `review`.
  `polish` is the only opt-out, and a large rewrite triggers one stricter
  minimal-edit retry before anything is applied.
- **Provider failover.** OpenAI (Responses API, Structured Outputs,
  `store=false`) is primary; Google Gemini (`gemini-3.5-flash-lite`) is the
  backup. Bounded retries with backoff, a Redis-backed circuit breaker, and
  sanitized 503s when both fail. Raw SDK exceptions never reach clients.
- **Privacy.** Submitted text and corrected full text are never persisted
  or logged. API keys, authorization headers, and raw provider responses
  are never logged. Feedback stores correction metadata only.
- **Abuse controls.** Redis-backed anonymous rate limits keyed on hashed
  client identity (raw IPs are never stored), body/text size limits,
  production-locked CORS, security headers.

## Stack

Python 3.13 · FastAPI · Pydantic v2 · SQLAlchemy 2 + Alembic · PostgreSQL
(anonymous feedback metadata) · Redis (rate limits + circuit breaker) ·
OpenAI SDK + Google GenAI SDK · Prometheus · Docker · uv.

## Development

```bash
uv sync                      # install with locked dependencies
make check                   # format, lint, typecheck, tests
make run                     # local server (test provider, no keys needed)
docker compose up --build    # full stack with Postgres + Redis
make migrations              # apply Alembic migrations
```

`PROVIDER_MODE=test` swaps in a deterministic in-process provider so the
full pipeline, CI, and smoke tests run without any API keys or paid calls.
Live provider tests are opt-in and never run in CI by default.

## Documentation

- [docs/architecture.md](docs/architecture.md)
- [docs/api.md](docs/api.md)
- [docs/provider-failover.md](docs/provider-failover.md)
- [docs/privacy.md](docs/privacy.md)
- [docs/security.md](docs/security.md)
- [docs/evaluations.md](docs/evaluations.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CONTRIBUTORS.md](CONTRIBUTORS.md).
