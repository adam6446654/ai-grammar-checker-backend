"""Health, readiness, and service metadata endpoints."""

from typing import cast

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.fake_redis import FakeRedis


def _app(client: TestClient) -> FastAPI:
    return cast(FastAPI, client.app)


def test_liveness_reflects_process_only(client: TestClient) -> None:
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "live"}


def test_readiness_fails_without_redis(client: TestClient) -> None:
    # base_env points Redis at a dead port; lifespan degrades to None.
    response = client.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "PROVIDER_UNAVAILABLE"
    assert body["error"]["details"]["checks"]["redis"] is False
    assert body["error"]["details"]["checks"]["database"] is True
    assert body["error"]["details"]["checks"]["provider_configured"] is True


def test_readiness_passes_with_redis(client: TestClient) -> None:
    fake = FakeRedis()
    _app(client).state.redis = fake
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {
            "database": True,
            "redis": True,
            "provider_configured": True,
        },
    }


def test_meta_advertises_capabilities(client: TestClient) -> None:
    response = client.get("/v1/meta")
    assert response.status_code == 200
    data = response.json()

    assert data["modes"] == ["grammar_only", "balanced", "polish", "learning"]
    assert set(data["categories"]) == {
        "grammar",
        "spelling",
        "punctuation",
        "word_choice",
        "clarity",
        "style",
        "tone",
        "consistency",
    }
    assert set(data["levels"]) == {"safe", "review", "optional"}
    assert {"en-US", "en-GB", "en-CA", "en-AU", "en-IN"} <= set(data["dialects"])
    assert "voicelock" in data["features"]
    assert "meaning_guard" in data["features"]
    assert data["limits"]["max_text_chars"] == 12_000
    assert data["limits"]["rate_limit_per_minute"] == 1000
    languages = {language["code"]: language for language in data["languages"]}
    assert set(languages) >= {"en"}
    assert "en-GB" in languages["en"]["dialects"]


def test_meta_limit_reflects_configuration(client: TestClient) -> None:
    # Settings are read once at startup and cached on app state.
    assert _app(client).state.settings.max_text_chars == 12_000
