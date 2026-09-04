<!-- Title: imperative, focused ("Guard contraction-style SVA fixes") -->

## What and why

<!-- One paragraph: what changes, what problem it solves. -->

## Product-promise checklist

The promise is *fix my grammar without rewriting me* — mark N/A where truly irrelevant.

- [ ] Conservative behavior preserved (no new silent rewrites)
- [ ] No user text, corrected text, keys, auth headers, or raw provider
      responses added to logs, metrics, or storage
- [ ] Offsets/protection/reconstruction stay backend-owned (no new model trust)
- [ ] Guard changes (VoiceLock / Meaning Guard / protected spans) carry eval evidence

## Verification

- [ ] `make check` passes locally (format, lint, strict mypy, pytest, evals)
- [ ] New behavior has tests; new behavioral promise has a `evals/dataset.jsonl` case
- [ ] No TODO placeholders, disabled tests, dead code, or hardcoded keys

## Related issues

<!-- e.g. "Closes #12" -->
