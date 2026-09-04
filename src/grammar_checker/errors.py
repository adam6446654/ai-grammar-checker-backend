"""API error taxonomy and the wire error envelope.

Every error surfaced over HTTP carries a stable machine-readable ``code``, a
safe user-facing ``message`` (never raw provider output), the request ID, and
a ``retryable`` hint. Raw SDK exceptions must never escape a route: translate
them into one of the :class:`AppError` subclasses below at the provider or
orchestration boundary.
"""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ErrorCode(StrEnum):
    """Stable, SCREAMING_SNAKE error codes exposed in the error envelope."""

    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNAUTHORIZED = "UNAUTHORIZED"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    RATE_LIMITED = "RATE_LIMITED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"


class ErrorBody(BaseModel):
    """The ``error`` object embedded in every error response."""

    model_config = ConfigDict(extra="forbid")

    code: ErrorCode
    message: str
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelope(BaseModel):
    """Consistent shape for all non-2xx responses."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    error: ErrorBody


class AppError(Exception):
    """Base class for errors that are safe to render as an error envelope.

    ``details`` is the most exposed channel: only include small, structured,
    caller-derivable facts. Never put provider response bodies, credentials,
    or user text here.
    """

    status_code: int = 500
    code: ErrorCode = ErrorCode.INTERNAL_ERROR
    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = details or {}

    def to_body(self) -> ErrorBody:
        return ErrorBody(
            code=self.code,
            message=self.message,
            retryable=self.retryable,
            details=self.details,
        )


class PayloadTooLargeError(AppError):
    status_code = 413
    code = ErrorCode.PAYLOAD_TOO_LARGE


class RateLimitedError(AppError):
    status_code = 429
    code = ErrorCode.RATE_LIMITED
    retryable = True

    def __init__(
        self,
        message: str,
        *,
        retry_after_seconds: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details=details)
        self.retry_after_seconds = retry_after_seconds


class ProviderUnavailableError(AppError):
    """All configured providers failed or the circuit is open."""

    status_code = 503
    code = ErrorCode.PROVIDER_UNAVAILABLE
    retryable = True


class NotFoundError(AppError):
    status_code = 404
    code = ErrorCode.NOT_FOUND
