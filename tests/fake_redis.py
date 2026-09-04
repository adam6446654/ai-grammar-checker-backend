"""Minimal async dict-backed stand-in for redis.asyncio.Redis.

Kept as an importable module (not a fixture-only class) so unit tests can
construct and mutate it directly.
"""

from typing import Any


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, Any] = {}
        self.fail = False

    def _guard(self) -> None:
        if self.fail:
            raise ConnectionError("redis down")

    async def get(self, key: str) -> Any:
        self._guard()
        return self.store.get(key)

    async def set(self, key: str, value: Any, ex: int | None = None, nx: bool = False) -> Any:
        self._guard()
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True

    async def incr(self, key: str) -> int:
        self._guard()
        value = int(self.store.get(key, 0)) + 1
        self.store[key] = value
        return value

    async def expire(self, key: str, seconds: int) -> bool:
        self._guard()
        return key in self.store

    async def delete(self, *keys: str) -> int:
        self._guard()
        removed = 0
        for key in keys:
            if key in self.store:
                del self.store[key]
                removed += 1
        return removed

    async def ping(self) -> bool:
        self._guard()
        return True

    async def aclose(self) -> None:
        return None
