# Privacy

The privacy model is deliberately simple: **user text is ephemeral**. This
document states exactly what is stored, transmitted, and logged — and what
never is.

## Text handling

- Submitted text and corrected full text exist **only in process memory**
  for the duration of one request. They are never written to disk, never
  sent to the database, and never emitted to logs.
- `POST /v1/grammar/feedback` cannot accept text at all: its Pydantic schema
  uses `extra="forbid"` and contains no text field, so a document cannot be
  smuggled in under any other name.
- Prometheus metrics and log events carry counts, durations, categories,
  and segment IDs — never text.

## What IS stored

Feedback metadata only, one row per accept/reject/ignore event
(`feedback` table, PostgreSQL):

| Column | Purpose |
| --- | --- |
| `id` | random UUID (row identity, not user identity) |
| `correction_id` | 24-hex anonymous HMAC-derived correction ID |
| `action` | `accepted` / `rejected` / `ignored` |
| `reason` | one of five predefined values, or NULL |
| `provider`, `model`, `mode`, `dialect` | which configuration produced the correction |
| `request_id` | correlation ID for support |
| `created_at` | timestamp |

There is deliberately **no column that could hold document content**. The
correction ID is an HMAC of (text fingerprint, segment, occurrence, edit
texts) under `CORRECTION_ID_SECRET` — it cannot be reversed to text, and it
is stable so repeated checks of the same text yield consistent IDs without
storing the text.

## What IS logged

Structured JSON events only: request ID, route, status, durations, char
counts, segment/correction counts, provider/model, failure classes, breaker
transitions. Two scrubbing layers protect accidents from becoming incidents:

1. Fields are whitelisted by construction — log calls take named metadata,
   never arbitrary payloads.
2. `logging_setup` additionally scrubs anything matching API-key shapes
   (`sk-…`, `AIza…`, `Bearer …`) to `[REDACTED]`.

A test (`tests/integration/test_no_text_in_logs.py`) submits text with a
unique marker plus an `Authorization` header and asserts neither the text,
the marker, the key, nor the word "Bearer" appears in captured logs, while
the logs are demonstrably non-empty.

## Provider transmission

Text is transmitted to the configured LLM providers (OpenAI primary, Gemini
backup) — that is inherent to the product. Provider calls use
`store=false` (Responses API) so OpenAI does not retain request/response
payloads for training. Raw provider responses are never logged.

## Secrets

- Secrets exist only as environment variables (`OPENAI_API_KEY`,
  `GEMINI_API_KEY`, `INTERNAL_API_KEY`, `CORRECTION_ID_SECRET`).
- They are never logged, never serialized into error messages, and never
  placed in the repo (`.env.example` carries placeholders only).
- Production startup validation refuses to run with the development
  correction-ID secret.

## Rate-limit identity

Anonymous client identity is a keyed hash (HMAC-SHA256, truncated) of the
client IP chain; raw IPs are never stored in Redis or the database. Only
`TRUSTED_PROXIES` CIDRs are honored when reading `X-Forwarded-For`.
