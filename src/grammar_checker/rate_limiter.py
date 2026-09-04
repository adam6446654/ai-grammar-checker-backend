"""Anonymous rate limiting backed by Redis.

Client identity is an HMAC of the client IP - raw IPs are never stored or
logged. Two fixed windows are enforced (per-minute and per-day). When Redis
is unavailable the limiter fails OPEN: availability beats strictness for a
free public endpoint, and the degradation is recorded in metrics.
"""

import hashlib
import hmac
import ipaddress
import logging
import time
from dataclasses import dataclass

from starlette.requests import Request

from grammar_checker.logging_setup import log_event
from grammar_checker.obs import metrics
from grammar_checker.redis_types import RedisLike

logger = logging.getLogger(__name__)

_WINDOW_MINUTE_SECONDS = 60
_WINDOW_DAY_SECONDS = 86_400
_KEY_TTL_MARGIN = 120


@dataclass(frozen=True)
class RateLimitVerdict:
    allowed: bool
    retry_after_seconds: int
    window: str  # "minute" | "day" | "" when allowed


def client_ip(request: Request, trusted_proxies: list[str]) -> str:
    """Best-effort client IP, honoring X-Forwarded-For only from trusted proxies.

    If the direct peer is not a configured trusted proxy, any forwarded
    header is ignored (it would be trivially spoofable).
    """
    peer = request.client.host if request.client else "unknown"
    if not trusted_proxies:
        return peer
    try:
        peer_addr = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    for candidate in trusted_proxies:
        try:
            if peer_addr in ipaddress.ip_network(candidate, strict=False):
                break
        except ValueError:
            continue
    else:
        return peer
    forwarded = request.headers.get("x-forwarded-for", "")
    first = forwarded.split(",")[0].strip()
    if first:
        return first
    return peer


def anonymous_client_hash(request: Request, secret: bytes, trusted_proxies: list[str]) -> str:
    """Irreversible per-client identity. The raw IP never leaves this function.

    The key is domain-separated from other uses of the shared secret.
    """
    ip = client_ip(request, trusted_proxies)
    return hmac.new(b"rate-limit-v1:" + secret, ip.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


class RateLimiter:
    def __init__(
        self,
        redis_client: RedisLike | None,
        *,
        per_minute: int,
        per_day: int,
        component: str = "rate_limiter",
    ) -> None:
        self._redis = redis_client
        self._per_minute = per_minute
        self._per_day = per_day
        self._component = component

    async def check(self, client_hash: str) -> RateLimitVerdict:
        """Increment both fixed windows; deny when either is exhausted."""
        if self._redis is None:
            # No Redis configured: limiting is disabled (used in tests).
            return RateLimitVerdict(True, 0, "")
        now = int(time.time())
        minute_key = f"rl:min:{client_hash}:{now // _WINDOW_MINUTE_SECONDS}"
        day_key = f"rl:day:{client_hash}:{now // _WINDOW_DAY_SECONDS}"
        try:
            minute_count = await self._incr_with_ttl(
                self._redis, minute_key, _WINDOW_MINUTE_SECONDS
            )
            day_count = await self._incr_with_ttl(self._redis, day_key, _WINDOW_DAY_SECONDS)
        except Exception:
            metrics.REDIS_ERRORS_TOTAL.labels(component=self._component).inc()
            log_event(logger, "grammar.ratelimit.redis_error", component=self._component)
            return RateLimitVerdict(True, 0, "")

        if minute_count > self._per_minute:
            metrics.RATE_LIMIT_BLOCKED_TOTAL.inc()
            reset = _WINDOW_MINUTE_SECONDS - (now % _WINDOW_MINUTE_SECONDS)
            return RateLimitVerdict(False, max(reset, 1), "minute")
        if day_count > self._per_day:
            metrics.RATE_LIMIT_BLOCKED_TOTAL.inc()
            reset = _WINDOW_DAY_SECONDS - (now % _WINDOW_DAY_SECONDS)
            return RateLimitVerdict(False, max(reset, 1), "day")
        return RateLimitVerdict(True, 0, "")

    async def _incr_with_ttl(self, redis: RedisLike, key: str, window: int) -> int:
        count = await redis.incr(key)
        if count == 1:
            await redis.expire(key, window + _KEY_TTL_MARGIN)
        return int(count)
