"""Rate limiter: fixed windows, fail-open on Redis outage, hashed identity."""

import asyncio

from grammar_checker.rate_limiter import RateLimiter, anonymous_client_hash
from tests.fake_redis import FakeRedis


def test_minute_window_blocks_beyond_limit(fake_redis: FakeRedis) -> None:
    limiter = RateLimiter(fake_redis, per_minute=2, per_day=100)
    verdicts = [asyncio.run(limiter.check("h1")) for _ in range(3)]
    assert [v.allowed for v in verdicts] == [True, True, False]
    assert verdicts[2].window == "minute"
    assert verdicts[2].retry_after_seconds >= 1


def test_day_window_blocks_beyond_limit(fake_redis: FakeRedis) -> None:
    limiter = RateLimiter(fake_redis, per_minute=10_000, per_day=3)
    verdicts = [asyncio.run(limiter.check("h2")) for _ in range(4)]
    assert [v.allowed for v in verdicts] == [True, True, True, False]
    assert verdicts[3].window == "day"


def test_clients_are_independent(fake_redis: FakeRedis) -> None:
    limiter = RateLimiter(fake_redis, per_minute=1, per_day=100)
    assert asyncio.run(limiter.check("a")).allowed
    assert asyncio.run(limiter.check("b")).allowed
    assert not asyncio.run(limiter.check("a")).allowed


def test_fail_open_when_redis_down(fake_redis: FakeRedis) -> None:
    fake_redis.fail = True
    limiter = RateLimiter(fake_redis, per_minute=1, per_day=1)
    assert asyncio.run(limiter.check("h")).allowed


def test_no_redis_allows_everything() -> None:
    limiter = RateLimiter(None, per_minute=1, per_day=1)
    assert asyncio.run(limiter.check("h")).allowed


def test_client_hash_stable_and_domain_separated() -> None:
    class FakeRequest:
        client = None

        def __init__(self) -> None:
            self.headers: dict[str, str] = {}

    request = FakeRequest()
    first = anonymous_client_hash(request, b"secret", [])  # type: ignore[arg-type]
    second = anonymous_client_hash(request, b"secret", [])  # type: ignore[arg-type]
    assert first == second and len(first) == 16
    other = anonymous_client_hash(request, b"other-secret", [])  # type: ignore[arg-type]
    assert first != other
