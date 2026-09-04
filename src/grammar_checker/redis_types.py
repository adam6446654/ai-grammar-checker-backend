"""Structural view of the ``redis.asyncio.Redis`` surface this app uses.

Declared with positional-only parameters and permissive returns so the real
async client and the test doubles both satisfy it without casts. Call sites
await the results; the protocol deliberately does not require ``async def``.
"""

from typing import Any, Protocol


class RedisLike(Protocol):
    """The Redis commands rate limiting and circuit breaking rely on."""

    def get(self, key: str, /) -> Any: ...

    def set(
        self,
        key: str,
        value: str,
        /,
        *,
        ex: int | None = ...,
        nx: bool = ...,
    ) -> Any: ...

    def incr(self, key: str, /) -> Any: ...

    def expire(self, key: str, seconds: int, /) -> Any: ...

    def delete(self, *keys: str) -> Any: ...
