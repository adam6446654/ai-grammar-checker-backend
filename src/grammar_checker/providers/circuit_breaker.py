"""Redis-backed circuit breaker with a per-process fallback.

State is shared across workers through Redis so the whole fleet opens the
circuit together. When Redis is unavailable the breaker degrades to an
in-process copy (documented limitation: per-worker, not per-fleet) and
counts the outage in metrics rather than failing requests.

States: CLOSED (normal) -> OPEN (failures >= threshold; cooldown running)
-> HALF_OPEN (cooldown elapsed; a single probe request is admitted). A
successful probe closes the breaker; a failed probe re-opens it.
"""

import logging
import time
from enum import IntEnum

from grammar_checker.logging_setup import log_event
from grammar_checker.obs import metrics
from grammar_checker.redis_types import RedisLike

logger = logging.getLogger(__name__)

FAILURE_WINDOW_SECONDS = 120


class BreakerState(IntEnum):
    CLOSED = 0
    HALF_OPEN = 1
    OPEN = 2


class CircuitBreaker:
    """One breaker instance per provider name."""

    def __init__(
        self,
        provider: str,
        redis_client: RedisLike | None,
        failure_threshold: int,
        cooldown_seconds: int,
    ) -> None:
        self.provider = provider
        self._redis = redis_client
        self._threshold = failure_threshold
        self._cooldown = cooldown_seconds
        # In-memory fallback state (mirrors the Redis keys).
        self._mem_failures = 0
        self._mem_open_until = 0.0
        self._state = BreakerState.CLOSED

    async def before_call(self) -> bool:
        """May a request use this provider right now?"""
        now = time.time()
        state = await self._current_state(now)
        self._publish(state)
        if state is BreakerState.OPEN:
            return False
        if state is BreakerState.HALF_OPEN:
            return await self._acquire_probe()
        return True

    async def record_success(self) -> None:
        await self._forget()
        self._publish(BreakerState.CLOSED)

    async def record_failure(self) -> None:
        now = time.time()
        failures = await self._increment_failures()
        if failures >= self._threshold:
            await self._open(now)

    # --- state resolution ---

    async def _current_state(self, now: float) -> BreakerState:
        open_until = await self._read_open_until()
        if open_until > now:
            return BreakerState.OPEN
        if open_until > 0:
            return BreakerState.HALF_OPEN
        failures = await self._read_failures()
        if failures >= self._threshold:
            await self._open(now)
            return BreakerState.OPEN
        return BreakerState.CLOSED

    def _publish(self, state: BreakerState) -> None:
        self._state = state
        metrics.CIRCUIT_BREAKER_STATE.labels(provider=self.provider).set(int(state))

    # --- Redis / memory access ---

    async def _read_open_until(self) -> float:
        if self._redis is None:
            return self._mem_open_until
        try:
            raw = await self._redis.get(_key(self.provider, "open_until"))
            value = raw.decode() if isinstance(raw, bytes) else raw
            return float(value) if value else 0.0
        except Exception:
            metrics.REDIS_ERRORS_TOTAL.labels(component="circuit_breaker").inc()
            return self._mem_open_until

    async def _read_failures(self) -> int:
        if self._redis is None:
            return self._mem_failures
        try:
            raw = await self._redis.get(_key(self.provider, "failures"))
            value = raw.decode() if isinstance(raw, bytes) else raw
            return int(value) if value else 0
        except Exception:
            metrics.REDIS_ERRORS_TOTAL.labels(component="circuit_breaker").inc()
            return self._mem_failures

    async def _increment_failures(self) -> int:
        self._mem_failures += 1
        if self._redis is None:
            return self._mem_failures
        try:
            count = await self._redis.incr(_key(self.provider, "failures"))
            await self._redis.expire(_key(self.provider, "failures"), FAILURE_WINDOW_SECONDS)
            return int(count)
        except Exception:
            metrics.REDIS_ERRORS_TOTAL.labels(component="circuit_breaker").inc()
            return self._mem_failures

    async def _open(self, now: float) -> None:
        open_until = now + self._cooldown
        self._mem_open_until = open_until
        if self._redis is not None:
            try:
                await self._redis.set(
                    _key(self.provider, "open_until"),
                    str(open_until),
                    ex=self._cooldown + 1,
                )
            except Exception:
                metrics.REDIS_ERRORS_TOTAL.labels(component="circuit_breaker").inc()
        self._publish(BreakerState.OPEN)
        log_event(
            logger,
            "grammar.breaker.opened",
            provider=self.provider,
            cooldown_seconds=self._cooldown,
        )

    async def _forget(self) -> None:
        self._mem_failures = 0
        self._mem_open_until = 0.0
        if self._redis is None:
            return
        try:
            await self._redis.delete(
                _key(self.provider, "failures"),
                _key(self.provider, "open_until"),
                _key(self.provider, "probe"),
            )
        except Exception:
            metrics.REDIS_ERRORS_TOTAL.labels(component="circuit_breaker").inc()

    async def _acquire_probe(self) -> bool:
        """Half-open admits exactly one concurrent probe (SET NX)."""
        if self._redis is None:
            return True
        try:
            granted = await self._redis.set(
                _key(self.provider, "probe"), "1", nx=True, ex=self._cooldown
            )
            return bool(granted)
        except Exception:
            metrics.REDIS_ERRORS_TOTAL.labels(component="circuit_breaker").inc()
            return True


def _key(provider: str, suffix: str) -> str:
    return f"grammar:cb:{provider}:{suffix}"
