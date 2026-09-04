"""Error envelope consistency across the HTTP surface."""

from fastapi.testclient import TestClient


def test_unknown_route_returns_not_found_envelope(client: TestClient) -> None:
    response = client.get("/v1/grammar/nope")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["request_id"]


def test_wrong_method_returns_method_not_allowed(client: TestClient) -> None:
    response = client.get("/v1/grammar/check")
    assert response.status_code == 405
    body = response.json()
    assert body["error"]["code"] == "METHOD_NOT_ALLOWED"


def test_malformed_json_returns_validation_error(client: TestClient) -> None:
    response = client.post(
        "/v1/grammar/check",
        content="{not json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["details"]["issues"]


def test_request_id_is_echoed_when_supplied(client: TestClient) -> None:
    response = client.post(
        "/v1/grammar/check",
        json={"text": "teh cat."},
        headers={"x-request-id": "my-trace-id-1234"},
    )
    assert response.status_code == 200
    assert response.headers["x-request-id"] == "my-trace-id-1234"
    assert response.json()["request_id"] == "my-trace-id-1234"


def test_security_headers_are_set(client: TestClient) -> None:
    response = client.get("/health/live")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
