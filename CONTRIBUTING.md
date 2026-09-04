# Contributing

Thanks for your interest in improving the grammar checker backend.

## Ground rules

1. **The product promise is law**: *fix my grammar without rewriting me.*
   Every correction returned to every user, no withheld results, no fake
   premium errors, no invented confidence scores. A change that weakens any
   of these needs a discussion first.
2. **Conservative by default.** When a guard (VoiceLock, Meaning Guard,
   protected spans) and a "better" correction disagree, the guard wins.
   If you must relax a guard, bring eval evidence.
3. **Text is ephemeral.** Never add a code path that logs or persists user
   text, corrected text, API keys, authorization headers, or raw provider
   responses. The log-scrubbing layers are a safety net, not a license.
4. **The backend decides.** Never move offset computation, span protection,
   or reconstruction trust into the model.

## Repository boundary

This project is entirely separate from `HADO564/neenja-ai-tools` (reference
material only). Do not port code from it, and never push to it as part of
working on this repository.

## Development setup

```bash
uv sync --frozen          # install locked dependencies
make check                # format-check + lint + typecheck + tests + evals
make run                  # local API on :8000, deterministic provider, no keys
```

No API keys are needed for development or CI (`PROVIDER_MODE=test` swaps in
a deterministic provider). Live provider testing is opt-in only.

## Workflow

1. Branch from `main`; keep PRs focused.
2. Run `make check` — all five gates must pass:
   `ruff format --check`, `ruff check`, `mypy` (strict), `pytest`, and the
   behavioral eval (`python -m evals.runner`, exit 0).
3. New behavior needs tests. A new behavioral promise needs both a unit test
   and a dataset case in `evals/dataset.jsonl`.
4. CI enforces the same gates on every PR; a red CI is a review blocker.

## Code style

- Ruff owns formatting (`line-length = 100`); mypy runs `strict` with
  `warn_unreachable`.
- Comments explain *why*, not *what*; docstrings state contracts.
- No TODO placeholders, no disabled tests, no dead code, no hardcoded keys.
- Error messages are user-safe: exception details and SDK text never leave
  the process; map failures to `AppError` subclasses.

## Commits

Small, imperative subjects ("Guard contraction-style SVA fixes"),
body explaining motivation when non-obvious. Do not commit `.env`, real
keys, or eval reports.

## Reporting issues

Use the issue templates. Security-relevant findings (key leakage, text
persistence, injection) go in a **private** message to the maintainer
listed in `CODEOWNERS`, not a public issue.
