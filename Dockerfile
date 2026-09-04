# Multi-stage build: dependency stage is cached independently of source code.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Locked dependency install first: this layer only rebuilds when the lockfile
# changes, which keeps everyday source edits cheap to docker-build.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev


FROM python:3.13-slim-bookworm AS runtime

# Unprivileged runtime user; the image never needs root.
RUN groupadd --system app && useradd --system --gid app --home /app app

WORKDIR /app
COPY --from=builder --chown=app:app /app /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    UV_NO_SYNC=1

USER app
EXPOSE 8080

# Migrations run before the server starts; alembic reads DATABASE_URL from
# the environment via application settings (compose sequences this after the
# database healthcheck).
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn grammar_checker.app:create_app --factory --host 0.0.0.0 --port 8080"]
