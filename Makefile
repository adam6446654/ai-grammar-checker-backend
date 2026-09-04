# Convenience wrapper around uv. Every target below also shows the raw
# uv command it runs, so the Makefile is never required.

.DEFAULT_GOAL := help
.PHONY: help install format lint format-check typecheck test eval check run \
        docker-build docker-up docker-down migrations

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

install: ## Install locked dependencies (uv sync --frozen)
	uv sync --frozen

format: ## Rewrite code with the formatter (uv run ruff format .)
	uv run ruff format .

lint: ## Lint (uv run ruff check .)
	uv run ruff check .

format-check: ## Verify formatting without rewriting (uv run ruff format --check .)
	uv run ruff format --check .

typecheck: ## Strict mypy (uv run mypy src tests evals)
	uv run mypy src tests evals

test: ## Run the test suite with the deterministic provider (uv run pytest)
	uv run pytest

eval: ## Run behavioral evals cred-free (uv run python -m evals.runner)
	uv run python -m evals.runner

check: ## format-check + lint + typecheck + test + eval
	uv run ruff format --check .
	uv run ruff check .
	uv run mypy src tests evals
	uv run pytest
	uv run python -m evals.runner

run: ## Local server on :8000 with the test provider (uv run uvicorn ...)
	PROVIDER_MODE=test DATABASE_URL=sqlite+aiosqlite:///./local.db \
		uv run uvicorn grammar_checker.app:create_app --factory --host 127.0.0.1 --port 8000

docker-build: ## Build the API image (docker compose build)
	docker compose build

docker-up: ## Start api + postgres + redis (docker compose up --build -d)
	docker compose up --build -d

docker-down: ## Stop the stack (docker compose down)
	docker compose down

migrations: ## Apply Alembic migrations with local settings (uv run alembic upgrade head)
	uv run alembic upgrade head
