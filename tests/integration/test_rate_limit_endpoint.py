"""Rate limiting at the HTTP boundary: enforced, then fail-open when Redis dies."""

from typing import cast

from fastapi import FastAPI
from fastapi.testclient import TestClient

from grammar_checker.rate_limiter import RateLimiter
from tests.fake_redis import FakeRedis


def _app(client: TestClient) -> FastAPI:
    return cast(FastAPI, client.app)


def _tight_limiter(client: TestClient) -> FakeRedis:
    fake = FakeRedis()
    _app(client).state.rate_limiter = RateLimiter(fake, per_minute=2, per_day=100_000)
    return fake


def test_third_request_within_minute_is_blocked(client: TestClient) -> None:
    _tight_limiter(client)
    for _ in range(2):
        response = client.post("/v1/grammar/check", json={"text": "teh cat."})
        assert response.status_code == 200

    response = client.post("/v1/grammar/check", json={"text": "teh cat."})
    assert response.status_code == 429
    body = response.json()
    assert body["error"]["code"] == "RATE_LIMITED"
    assert body["error"]["retryable"] is True
    assert body["error"]["details"]["window"] == "minute"
    assert response.headers["retry-after"].isdigit()
    assert int(response.headers["retry-after"]) >= 1


def test_daily_window_can_also_block(client: TestClient) -> None:
    fake = FakeRedis()
    _app(client).state.rate_limiter = RateLimiter(fake, per_minute=1000, per_day=3)
    for _ in range(3):
        assert client.post("/v1/grammar/check", json={"text": "hi."}).status_code == 200
    response = client.post("/v1/grammar/check", json={"text": "hi."})
    assert response.status_code == 429
    assert response.json()["error"]["details"]["window"] == "day"


def test_rate_limiting_fails_open_when_redis_unavailable(client: TestClient) -> None:
    fake = _tight_limiter(client)
    fake.fail = True
    for _ in range(5):
        response = client.post("/v1/grammar/check", json={"text": "teh cat."})
        assert response.status_code == 200


def test_identity_is_hashed_never_raw_ip(client: TestClient) -> None:
    fake = _tight_limiter(client)
    client.post("/v1/grammar/check", json={"text": "hi."})
    # Keys look like rl:{min|day}:<16-hex identity>:<window bucket> - the raw
    # peer address ("testclient") never appears.
    for key in fake.store:
        parts = key.split(":")
        assert parts[0] == "rl" and parts[1] in {"min", "day"}
        assert len(parts[2]) == 16
        int(parts[2], 16)
        assert "testclient" not in key
