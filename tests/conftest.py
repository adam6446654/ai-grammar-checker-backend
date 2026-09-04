"""Shared fixtures: environment isolation, app client, fakes."""

import sqlite3
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.fake_redis import FakeRedis

_FEEDBACK_DDL = """
CREATE TABLE IF NOT EXISTS feedback (
    id VARCHAR(36) PRIMARY KEY,
    correction_id VARCHAR(24) NOT NULL,
    action VARCHAR(16) NOT NULL,
    reason VARCHAR(32),
    category VARCHAR(32) NOT NULL,
    provider VARCHAR(32) NOT NULL,
    model VARCHAR(64) NOT NULL,
    mode VARCHAR(16) NOT NULL,
    dialect VARCHAR(16) NOT NULL,
    request_id VARCHAR(64),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
)
"""


@pytest.fixture
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> dict[str, str]:
    """Deterministic local-mode configuration for every test."""
    env = {
        "ENV": "local",
        "LOG_LEVEL": "INFO",
        "PROVIDER_MODE": "test",
        "REDIS_URL": "redis://localhost:6390/0",  # nothing listens; fail fast
        "DATABASE_URL": f"sqlite+aiosqlite:///{tmp_path / 'api.db'}",
        "CORRECTION_ID_SECRET": "test-correction-secret",
        "INTERNAL_API_KEY": "test-internal-key",
        "RATE_LIMIT_PER_MINUTE": "1000",
        "RATE_LIMIT_PER_DAY": "100000",
        "CORS_ORIGINS": "",
        "TRUSTED_PROXIES": "",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return env


@pytest.fixture
def app(base_env: dict[str, str]) -> Any:
    from grammar_checker.app import create_app
    from grammar_checker.config import get_settings

    get_settings.cache_clear()
    return create_app()


@pytest.fixture
def client(app: Any, tmp_path: Any) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        # Initialize the sqlite schema directly; production schema management
        # is Alembic's job and is covered separately in test_migrations.
        db_path = str(tmp_path / "api.db")
        connection = sqlite3.connect(db_path)
        try:
            connection.execute(_FEEDBACK_DDL)
            connection.commit()
        finally:
            connection.close()
        yield test_client


@pytest.fixture
def fake_redis() -> FakeRedis:
    return FakeRedis()
