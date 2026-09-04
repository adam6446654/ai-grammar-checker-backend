# API reference

Base URL (local): `http://localhost:8000`. All bodies are JSON; unknown
request fields are rejected with `422`, never silently dropped.

## POST /v1/grammar/check

Returns every correction for the submitted text. Nothing is withheld behind
a tier and no fabricated confidence scores exist.

Request:

```json
{
  "text": "Teh cat sat here quietly.",
  "language": "auto",
  "dialect": "auto",
  "mode": "balanced",
  "intent": "general",
  "target_tone": null,
  "protected_terms": ["ProductName"],
  "custom_style_rules": ["Prefer active voice."]
}
```

| Field | Constraints |
| --- | --- |
| `text` | required, 1–12 000 chars, non-blank |
| `language` | `auto` or a registered language (`en`, …) |
| `dialect` | `auto`, `en-US`, `en-GB`, `en-CA`, `en-AU`, `en-IN` |
| `mode` | `grammar_only` (conservative) · `balanced` (default) · `polish` (rewriting allowed) · `learning` (explanations emphasized) |
| `intent` | `general` (default), `casual`, `business`, `academic`, `creative`, `technical`, `social` |
| `target_tone` | optional, ≤ 200 chars |
| `protected_terms` | ≤ 50 terms, each ≤ 100 chars; never edited |
| `custom_style_rules` | ≤ 20 rules, each ≤ 300 chars; validated before use |

Response (abridged):

```json
{
  "request_id": "b0c1…",
  "provider": "openai",
  "model": "gpt-5.6-luna",
  "mode": "balanced",
  "dialect": "en-US",
  "intent": "general",
  "change_ratio": 0.12,
  "corrected_text": "The cat sat here quietly.",
  "corrections": [
    {
      "id": "9f2c01e4a7b83d56c0a14e22",
      "segment_id": "seg-0001",
      "start": 0,
      "end": 3,
      "original": "Teh",
      "replacement": "The",
      "category": "spelling",
      "level": "safe",
      "explanation": "Misspelling of 'the'.",
      "rule_id": "SPELLING_TEH",
      "meaning_guard": false,
      "voicelock": false
    }
  ],
  "segments": [
    {"id": "seg-0001", "start": 0, "end": 25, "unchanged": false}
  ],
  "degraded_segments": [],
  "dropped_corrections": 0
}
```

Notes:

- `start`/`end` are character offsets into the **original** text and satisfy
  `text[start:end] == original`. Applying all corrections in order
  reconstructs `corrected_text` exactly.
- `level` is `safe`, `review` (possibly meaning- or voice-affecting — the
  caller decides), or `optional` (non-objective suggestions).
- `degraded_segments` lists segments where VoiceLock demoted an invasive
  rewrite; `dropped_corrections` counts corrections removed by guards.
- Categories: `grammar`, `spelling`, `punctuation`, `word_choice`,
  `clarity`, `style`, `tone`, `consistency`.

## POST /v1/grammar/feedback

Anonymous accept/reject/ignore signal. The body has **no text fields** (the
schema rejects unknown fields, so a document cannot be smuggled in).

```json
{"correction_id": "9f2c01e4a7b83d56c0a14e22", "action": "rejected", "reason": "changed_meaning", "request_id": "b0c1…"}
```

- `action`: `accepted` · `rejected` · `ignored`
- `reason` (optional): `incorrect_correction` · `changed_meaning` ·
  `style_preference` · `false_positive` · `other`

Response: `{"status": "received"}`. Unknown correction IDs are accepted and
labelled `unknown` so the endpoint cannot be used to probe state.

## GET /v1/meta

Advertises capabilities: modes, categories, levels, dialects, feature flags
(`voicelock`, `meaning_guard`), and limits (mirrors server config, e.g.
`max_text_chars`, `rate_limit_per_minute`).

## GET /health/live

Process liveness: `{"status": "live"}`.

## GET /health/ready

Readiness of database, Redis, and provider configuration. Returns `200` with
`{"status": "ready", "checks": {...}}` or `503 PROVIDER_UNAVAILABLE` with the
failing check. Makes no paid LLM calls.

## GET /internal/metrics

Prometheus exposition, bearer-protected by `INTERNAL_API_KEY`:

```
Authorization: Bearer $INTERNAL_API_KEY
```

Missing or wrong key → `401`. If no key is configured the endpoint returns
`404` — an unauthenticated deployment does not advertise a metrics surface.

## Error envelope

Every error uses one shape (`content-type: application/json`):

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Request validation failed.",
    "retryable": false,
    "request_id": "b0c1…",
    "details": {"issues": [{"loc": ["body", "text"], "msg": "…"}]}
  }
}
```

| Status | Code | Retryable |
| --- | --- | --- |
| 401 | `UNAUTHORIZED` | no |
| 404 | `NOT_FOUND` | no |
| 405 | `METHOD_NOT_ALLOWED` | no |
| 413 | `PAYLOAD_TOO_LARGE` | no |
| 422 | `VALIDATION_ERROR` | no |
| 429 | `RATE_LIMITED` | yes (see `Retry-After`) |
| 503 | `PROVIDER_UNAVAILABLE` | yes |
| 500 | `INTERNAL_ERROR` | no |

Raw SDK/provider exceptions never appear in any response; upstream failures
are mapped to the sanitized classes above.
