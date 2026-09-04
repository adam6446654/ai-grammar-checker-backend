"""Circuit breaker: open on threshold, single half-open probe, memory fallback."""

import asyncio
import time

from grammar_checker.providers.circuit_breaker import BreakerState, CircuitBreaker
from tests.fake_redis import FakeRedis


def _breaker(
    redis: FakeRedis | None = None, *, threshold: int = 3, cooldown: int = 0
) -> CircuitBreaker:
    return CircuitBreaker("openai", redis, failure_threshold=threshold, cooldown_seconds=cooldown)


def test_closed_admits_requests() -> None:
    breaker = _breaker(FakeRedis())
    assert asyncio.run(breaker.before_call())
    assert breaker._state is BreakerState.CLOSED


def test_opens_after_threshold_failures() -> None:
    redis = FakeRedis()
    breaker = _breaker(redis, threshold=2, cooldown=60)
    asyncio.run(breaker.record_failure())
    assert asyncio.run(breaker.before_call())
    asyncio.run(breaker.record_failure())
    assert not asyncio.run(breaker.before_call())
    # State is shared via Redis so any worker would see it.
    assert redis.store["grammar:cb:openai:open_until"]


def test_success_resets_failure_count() -> None:
    breaker = _breaker(FakeRedis(), threshold=2, cooldown=60)
    asyncio.run(breaker.record_failure())
    asyncio.run(breaker.record_success())
    asyncio.run(breaker.record_failure())
    assert asyncio.run(breaker.before_call())


def test_half_open_admits_single_probe_with_redis() -> None:
    redis = FakeRedis()
    breaker = _breaker(redis, threshold=1, cooldown=0)
    asyncio.run(breaker.record_failure())
    # Cooldown of 0 expires immediately -> HALF_OPEN; one probe wins.
    assert asyncio.run(breaker.before_call())
    assert not asyncio.run(breaker.before_call())


def test_successful_probe_closes_breaker() -> None:
    redis = FakeRedis()
    breaker = _breaker(redis, threshold=1, cooldown=0)
    asyncio.run(breaker.record_failure())
    assert asyncio.run(breaker.before_call())
    asyncio.run(breaker.record_success())
    assert asyncio.run(breaker.before_call())
    assert "grammar:cb:openai:open_until" not in redis.store


def test_memory_fallback_without_redis() -> None:
    breaker = _breaker(None, threshold=2, cooldown=60)
    asyncio.run(breaker.record_failure())
    assert asyncio.run(breaker.before_call())
    asyncio.run(breaker.record_failure())
    assert not asyncio.run(breaker.before_call())
    assert breaker._mem_open_until > time.time() - 1


def test_redis_outage_falls_back_to_memory() -> None:
    redis = FakeRedis()
    breaker = _breaker(redis, threshold=2, cooldown=60)
    asyncio.run(breaker.record_failure())
    redis.fail = True
    asyncio.run(breaker.record_failure())
    # Redis read fails -> memory copy (2 failures >= threshold) opens it.
    assert not asyncio.run(breaker.before_call())
