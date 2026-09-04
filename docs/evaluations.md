# Evaluations

Unit and integration tests prove the machinery works; behavioral evals prove
the **product** behaves — that it fixes grammar without rewriting people.

## Layout

```
evals/
  dataset.jsonl   # 42 labeled cases, one JSON object per line
  runner.py       # executes cases through the real orchestrator
  reports/        # machine-readable eval-report.json (git-ignored)
```

Every case runs through the same `Orchestrator` the API uses — no shortcut
path — with the deterministic test provider (`--provider test`, default,
credential-free) or the real configured providers (`--provider live`,
opt-in only, needs `OPENAI_API_KEY`/`GEMINI_API_KEY`).

```bash
make eval                                          # or:
uv run python -m evals.runner                      # cred-free gate, EXIT 0/1
uv run python -m evals.runner --provider live      # real LLMs; never required for CI
```

## Case format

```json
{"id": "sva-he-dont", "category": "subject_verb_agreement",
 "text": "he don't like olives.",
 "expected_fixes": [["he don't", "he doesn't"]],
 "must_survive": [], "mode": "grammar_only", "dialect": "auto",
 "notes": "contraction must survive the fix"}
```

| Field | Meaning |
| --- | --- |
| `expected_fixes` | exact `(original, replacement)` pairs that must appear |
| `expect_no_changes` | the text is already correct/voice-legitimate; zero corrections expected |
| `must_survive` | substrings that must exist byte-for-byte after correction |
| `protected_terms` | user-declared protected spans (also integrity-checked) |
| `mode` / `dialect` | check mode and dialect for the case |

The dataset covers: subject-verb agreement, articles, tense, pronouns,
prepositions, punctuation, spelling, homophones, dialect pairs,
already-correct text, false-positive traps ("That that…", "Buffalo
buffalo…", "had had"), casual/slang/profane voice, creative fragments,
markdown, code fences and inline code, URLs, emails, paths, env vars,
template vars, numbers/currency/dates/percentages, negation, modals, quoted
values, citations, proper nouns, non-native phrasing, ambiguous ownership,
and prompt injection as data.

## Metrics

| Metric | Definition |
| --- | --- |
| correction success | expected fix pairs found among produced corrections |
| no-op rate | cases with expected fixes that produced zero corrections |
| false-positive rate | corrections on `expect_no_changes` cases — **gate: 0.0** |
| protected-span integrity | cases where all protected spans, protected terms, and `must_survive` values survived — **gate: 1.0** |
| meaning-guard violations | `safe`-level corrections that fail Meaning Guard's `evaluate_edit` — **gate: 0** |
| format preservation | fence/backtick/brace counts and line-start markers unchanged |
| schema validity | independent re-verification: 24-hex IDs, enums, offsets in bounds and slicing to `original`, non-overlap, `apply_edits` reconstruction == `corrected_text`, ratio ≤ 1.0 |
| excessive rewrite rate | `grammar_only` runs with change ratio > 0.6 |

Integrity measures **protected spans + protected terms + explicit
`must_survive` only** — deliberately not meaning tokens: a wrong "don't"
legitimately becomes "doesn't", and policing that as an integrity failure
would punish correct behavior. Meaning Guard compliance is measured
separately and is the thing that must stay at zero violations.

## Gates

`_gate_ok` fails the run (exit 1) unless: protected-span integrity = 100%,
schema validity = 100%, meaning-guard violations = 0, false-positive rate =
0%. The non-gate metrics (correction success, no-op rate, excessive
rewrite) are tracked over time — with the deterministic provider the
current baseline is **100% correction success, 0% no-op, 0% excessive
rewrite**; the live-provider baseline is expected to differ and is only
meaningful once run with real keys.

## CI

CI runs the cred-free eval on every PR and push to `main`
(`.github/workflows/ci.yml`), so a behavioral regression fails the build.
Live evals are documented here, opt-in, and never run in CI — they cost
money and need secrets, and forks must not receive any.

## Extending

Add a JSONL line with a new `category` (register it in `_DATASET_CATEGORIES`
in `runner.py`) and, where relevant, `expected_fixes`/`must_survive`. Any
new product behavior promise deserves both a unit test and a dataset case.
