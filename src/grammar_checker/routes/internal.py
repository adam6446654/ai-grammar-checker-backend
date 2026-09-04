"""Internal endpoints: Prometheus metrics, guarded by a bearer key."""

import hmac
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security.utils import get_authorization_scheme_param

from grammar_checker.deps import SettingsDep
from grammar_checker.errors import AppError, ErrorCode, NotFoundError
from grammar_checker.logging_setup import log_event
from grammar_checker.obs.metrics import render_metrics

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal", tags=["internal"])


def require_internal_key(request: Request, settings: SettingsDep) -> None:
    """Constant-time bearer check; disabled only when no key is configured."""
    if settings.internal_api_key is None:
        # 404 rather than 401/500: no key configured means the endpoint is
        # not part of this deployment - and we do not advertise that it
        # exists at all.
        raise NotFoundError("Resource not found.")
    scheme, param = get_authorization_scheme_param(request.headers.get("authorization", ""))
    expected = settings.internal_api_key.get_secret_value()
    if (
        scheme.lower() != "bearer"
        or not param
        or not hmac.compare_digest(param.encode(), expected.encode())
    ):
        error = AppError("Unauthorized.")
        error.status_code = 401
        error.code = ErrorCode.UNAUTHORIZED
        raise error
    log_event(logger, "grammar.internal.metrics_accessed")


@router.get(
    "/metrics",
    responses={401: {"description": "Missing or invalid bearer key"}},
    summary="Prometheus metrics (bearer key required)",
    response_class=Response,
)
async def metrics_endpoint(
    _guard: Annotated[None, Depends(require_internal_key)],
) -> Response:
    return Response(content=render_metrics(), media_type="text/plain; version=0.0.4")
