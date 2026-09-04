# Architecture

## The one-sentence version

The backend segments text deterministically, asks an LLM to return corrected
text per segment (never offsets), and then re-derives every correction from
its own diff — so the model can suggest, but only the backend can decide
what changed, where, and whether it is safe to apply.

## Request flow

```
POST /v1/grammar/check
        │
        ▼
┌───────────────────────────── middleware ──────────────────────────────┐
│ security headers → request id → body size limit (200 KB)             │
└───────────────────────────────────────────────────────────────────────┘
        │
        ▼
   Pydantic validation (CheckRequest: text ≤ 12 000 chars, mode,
   dialect, intent, protected_terms, custom_style_rules)
        │
        ▼
   Rate limiter (Redis; hashed client identity; minute + day windows)
        │
        ▼
┌────────────────────────── Orchestrator.run ───────────────────────────┐
│ 1. build_segments: split text into checkable sentences/paragraphs    │
│    with stable IDs (seg-0001…); code fences, inline code, and user   │
│    terms become STRUCTURAL segments that never reach the provider.   │
│ 2. find_protected_spans: URLs, emails, paths, env vars, template     │
│    placeholders, hashes, markdown link destinations.                 │
│ 3. ProviderRouter.check (see provider-failover.md).                  │
│ 4. Per checkable segment:                                            │
│      _claim_edits    – bind claimed edits to real occurrences        │
│      _reconcile      – local diff is authoritative; claims that do   │
│                        not reproduce the corrected text are replaced │
│                        by diff-derived edits                         │
│      _resolve_overlaps – earliest edit wins, later overlaps dropped  │
│      _apply_guards   – Meaning Guard + VoiceLock verdicts,           │
│                        deterministic review levels (no confidence    │
│                        scores)                                       │
│ 5. VoiceLock ratio: if any segment's change ratio exceeds the mode   │
│    budget, one stricter minimal-edit retry runs; if the retry is not │
│    strictly better, the first result stands. Still-invasive segments │
│    are demoted greedily (smallest objective edits first) and         │
│    reported in degraded_segments.                                    │
│ 6. _finalize: HMAC-derived stable correction IDs, segment-relative   │
│    offsets re-based onto the full text, corrections sorted.          │
└───────────────────────────────────────────────────────────────────────┘
        │
        ▼
   apply_edits(text, corrections) → corrected_text is reconstructed from
   the backend's own validated edits, never from provider output text.
        │
        ▼
   CheckResponse (+ Prometheus counters, structured log event; text never
   logged or persisted)
```

## Module map

| Path | Responsibility |
| --- | --- |
| `src/grammar_checker/app.py` | FastAPI factory, lifespan (Redis, DB, index), exception handlers, middleware wiring |
| `src/grammar_checker/config.py` | `Settings` via pydantic-settings; production hardening validated at startup |
| `src/grammar_checker/orchestrator.py` | Pipeline described above |
| `src/grammar_checker/text/segmentation.py` | Stable-ID segmentation; structural segments |
| `src/grammar_checker/text/protected_spans.py` | Deterministic protected-span detection |
| `src/grammar_checker/text/diff.py` | `RawEdit`, `apply_edits`, `change_ratio`, segment diff |
| `src/grammar_checker/guard/meaning_guard.py` | Meaning tokens + per-edit violation verdicts |
| `src/grammar_checker/guard/voicelock.py` | Voice traits, per-mode policies, change-ratio thresholds |
| `src/grammar_checker/providers/` | Provider protocol, OpenAI (primary), Gemini (backup), deterministic test provider, circuit breaker, router |
| `src/grammar_checker/correction_ids.py` | HMAC-derived anonymous correction IDs + text fingerprints |
| `src/grammar_checker/correction_index.py` | In-memory mapping of correction ID → metadata (for feedback) |
| `src/grammar_checker/rate_limiter.py` | Redis minute/day windows; fails open on Redis errors |
| `src/grammar_checker/db/` | SQLAlchemy model (feedback metadata only) + repositories |
| `alembic/` | Migrations (no `create_all` in production) |
| `src/grammar_checker/routes/` | `grammar.py`, `meta.py`, `health.py`, `internal.py` |
| `src/grammar_checker/obs/` | Prometheus metrics |
| `src/grammar_checker/logging_setup.py` | JSON logging; secret scrubbing; no text fields |
| `evals/` | Behavioral dataset + runner (see evaluations.md) |

## Key invariants

1. **Model never supplies offsets.** The only inputs the LLM has are segment
   texts; its claims are validated against real occurrences, and the local
   diff is the source of truth whenever claims and corrected text disagree.
2. **Protected spans are backend-computed.** Any edit overlapping a protected
   span is dropped before the model's output is ever trusted.
3. **Every correction is returned.** There is no paid tier, no withheld
   results, no fabricated premium errors, no invented confidence values.
   Levels are deterministic: `safe`, `review`, `optional`.
4. **Reconstruction is verified.** `apply_edits` over the returned edits must
   reproduce `corrected_text`; the same property is asserted by tests and
   evals.
5. **VoiceLock allows one retry, never a loop.** A stricter retry runs at
   most once and is accepted only when strictly better (lower worst
   segment ratio).
6. **Text is ephemeral.** The request text and corrected text live only in
   process memory for the duration of the request. Neither is logged nor
   persisted; feedback stores correction metadata only.

## Failure surfaces

- Invalid input → `422 VALIDATION_ERROR` (or `413 PAYLOAD_TOO_LARGE` above
  limits).
- Redis down → rate limiter fails open; readiness reports redis unhealthy.
- One provider down → router fails over; breaker state per provider.
- Both providers unavailable/broken → sanitized `503 PROVIDER_UNAVAILABLE`.
- Feedback DB down → feedback returns `503`; checks are unaffected.
