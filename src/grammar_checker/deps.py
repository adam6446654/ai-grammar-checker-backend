"""FastAPI dependency wiring."""

from typing import Annotated, cast

from fastapi import Depends, Request
from redis.asyncio import Redis

from grammar_checker.config import Settings
from grammar_checker.correction_index import CorrectionIndex
from grammar_checker.db.repository import FeedbackRepository
from grammar_checker.errors import RateLimitedError
from grammar_checker.orchestrator import Orchestrator
from grammar_checker.rate_limiter import RateLimiter, anonymous_client_hash


def get_app_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_redis(request: Request) -> Redis | None:
    return cast("Redis | None", request.app.state.redis)


def get_orchestrator(request: Request) -> Orchestrator:
    return cast(Orchestrator, request.app.state.orchestrator)


def get_feedback_repository(request: Request) -> FeedbackRepository:
    return cast(FeedbackRepository, request.app.state.feedback_repository)


def get_rate_limiter(request: Request) -> RateLimiter:
    return cast(RateLimiter, request.app.state.rate_limiter)


def get_correction_index(request: Request) -> CorrectionIndex:
    return cast(CorrectionIndex, request.app.state.correction_index)


SettingsDep = Annotated[Settings, Depends(get_app_settings)]


async def enforce_rate_limit(
    request: Request,
    limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    settings: SettingsDep,
) -> str:
    """Dependency on public routes: raises 429 when a window is exhausted."""
    secret = settings.correction_id_secret.get_secret_value().encode("utf-8")
    client_hash = anonymous_client_hash(request, secret, settings.trusted_proxies)
    verdict = await limiter.check(client_hash)
    if not verdict.allowed:
        raise RateLimitedError(
            "Too many requests. Please retry later.",
            retry_after_seconds=verdict.retry_after_seconds,
            details={"window": verdict.window, "retry_after_seconds": verdict.retry_after_seconds},
        )
    return client_hash
