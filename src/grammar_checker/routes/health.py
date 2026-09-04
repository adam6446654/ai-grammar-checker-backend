"""Health endpoints.

``/health/live`` reflects the process only. ``/health/ready`` probes
infrastructure (database, Redis) - it never issues paid LLM calls.
"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from redis.asyncio import Redis

from grammar_checker.deps import SettingsDep, get_redis
from grammar_checker.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/health/live", summary="Liveness probe")
async def live() -> dict[str, str]:
    return {"status": "live"}


@router.get(
    "/health/ready",
    summary="Readiness probe (infrastructure, no LLM calls)",
    responses={503: {"description": "Not ready: an infrastructure check failed"}},
)
async def ready(
    request: Request,
    settings: SettingsDep,
    redis: Annotated[Redis | None, Depends(get_redis)],
) -> dict[str, Any]:
    checks: dict[str, bool] = {}
    database = request.app.state.database
    checks["database"] = await database.ping()
    checks["redis"] = await _ping_redis(redis)
    if settings.provider_mode == "live" and not (
        settings.openai_configured or settings.gemini_configured
    ):
        checks["provider_configured"] = False
    else:
        checks["provider_configured"] = True

    if not all(checks.values()):
        error = AppError("The service is not ready.", details={"checks": checks})
        error.status_code = 503
        error.code = ErrorCode.PROVIDER_UNAVAILABLE
        error.retryable = True
        raise error
    return {"status": "ready", "checks": checks}


async def _ping_redis(redis: Redis | None) -> bool:
    if redis is None:
        # Redis is optional at startup (degraded mode); readiness treats a
        # missing connection as not ready so operators notice.
        return False
    try:
        return bool(await redis.ping())
    except Exception:
        return False
