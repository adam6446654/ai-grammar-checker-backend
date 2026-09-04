"""Protected internal metrics endpoint: auth-gated, text-free."""

import pytest
from fastapi.testclient import TestClient


def test_metrics_requires_auth(client: TestClient) -> None:
    response = client.get("/internal/metrics")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


def test_metrics_rejects_wrong_key(client: TestClient) -> None:
    response = client.get("/internal/metrics", headers={"authorization": "Bearer wrong-key-123"})
    assert response.status_code == 401


def test_metrics_serve_prometheus_text(client: TestClient) -> None:
    client.post("/v1/grammar/check", json={"text": "teh cat sat."})
    response = client.get(
        "/internal/metrics",
        headers={"authorization": "Bearer test-internal-key"},
    )
    assert response.status_code == 200
    body = response.text
    for name in (
        "grammar_http_requests_total",
        "grammar_http_request_latency_seconds",
        "grammar_provider_configured",
    ):
        assert name in body
    # Metrics carry no user content.
    assert "teh cat" not in body


def test_metrics_disabled_without_key(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # With no INTERNAL_API_KEY configured the endpoint does not exist (404).
    monkeypatch.delenv("INTERNAL_API_KEY")
    from grammar_checker.app import create_app
    from grammar_checker.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as fresh:
        response = fresh.get("/internal/metrics")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"
