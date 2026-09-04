"""Public grammar routes: check + feedback."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from grammar_checker.correction_index import CorrectionIndex
from grammar_checker.db.repository import FeedbackRepository
from grammar_checker.deps import (
    SettingsDep,
    enforce_rate_limit,
    get_correction_index,
    get_feedback_repository,
    get_orchestrator,
)
from grammar_checker.errors import AppError, ErrorCode, PayloadTooLargeError
from grammar_checker.logging_setup import log_event
from grammar_checker.obs import metrics
from grammar_checker.orchestrator import Orchestrator
from grammar_checker.schemas.requests import CheckRequest, FeedbackRequest
from grammar_checker.schemas.responses import CheckResponse, FeedbackResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/grammar", tags=["grammar"])


@router.post(
    "/check",
    response_model=CheckResponse,
    responses={
        413: {"description": "Text exceeds the maximum allowed length"},
        429: {"description": "Rate limit exceeded"},
        503: {"description": "All providers unavailable"},
    },
    summary="Check text for grammar issues",
)
async def check(
    request: Request,
    body: CheckRequest,
    orchestrator: Annotated[Orchestrator, Depends(get_orchestrator)],
    settings: SettingsDep,
    _client: Annotated[str, Depends(enforce_rate_limit)],
) -> CheckResponse:
    if len(body.text) > settings.max_text_chars:
        raise PayloadTooLargeError(
            "Submitted text exceeds the maximum allowed length.",
            details={"max_text_chars": settings.max_text_chars},
        )
    metrics.INPUT_CHARS.labels(route="/v1/grammar/check").observe(len(body.text))
    request_id = getattr(request.state, "request_id", "-")
    return await orchestrator.run(body, request_id)


@router.post(
    "/feedback",
    response_model=FeedbackResponse,
    responses={
        429: {"description": "Rate limit exceeded"},
        503: {"description": "Feedback storage unavailable"},
    },
    summary="Report whether a correction was accepted",
)
async def feedback(
    body: FeedbackRequest,
    repository: Annotated[FeedbackRepository, Depends(get_feedback_repository)],
    index: Annotated[CorrectionIndex, Depends(get_correction_index)],
    _client: Annotated[str, Depends(enforce_rate_limit)],
) -> FeedbackResponse:
    # Metadata comes from the check-time index (never text); unknown IDs
    # degrade to "unknown" placeholders in the stored row.
    meta = index.lookup(body.correction_id)
    stored = await repository.add(
        correction_id=body.correction_id,
        action=body.action,
        reason=body.reason,
        category=meta.category if meta else "unknown",
        provider=meta.provider if meta else "unknown",
        model=meta.model if meta else "unknown",
        mode=meta.mode if meta else "unknown",
        dialect=meta.dialect if meta else "unknown",
        request_id=body.request_id,
    )
    if not stored:
        error = AppError("Feedback could not be recorded right now; please retry later.")
        error.status_code = 503
        error.code = ErrorCode.PROVIDER_UNAVAILABLE
        error.retryable = True
        raise error
    metrics.FEEDBACK_TOTAL.labels(action=body.action).inc()
    log_event(
        logger,
        "grammar.feedback.received",
        action=body.action,
        identified=meta is not None,
        has_reason=body.reason is not None,
    )
    return FeedbackResponse()
