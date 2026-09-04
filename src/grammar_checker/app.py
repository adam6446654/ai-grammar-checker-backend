"""Application factory: wiring, lifespan, error handlers, middleware."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from starlette.exceptions import HTTPException as StarletteHTTPException

from grammar_checker import __version__
from grammar_checker.config import Settings, get_settings
from grammar_checker.correction_index import CorrectionIndex
from grammar_checker.db import Database, FeedbackRepository
from grammar_checker.errors import (
    AppError,
    ErrorCode,
    ErrorEnvelope,
    ProviderUnavailableError,
)
from grammar_checker.logging_setup import configure_logging, log_event, log_event_error
from grammar_checker.middleware import (
    BodyLimitMiddleware,
    MetricsMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from grammar_checker.obs import metrics
from grammar_checker.orchestrator import Orchestrator
from grammar_checker.providers.base import GrammarProvider, ProviderError
from grammar_checker.providers.circuit_breaker import CircuitBreaker
from grammar_checker.providers.gemini_provider import GeminiProvider
from grammar_checker.providers.openai_provider import OpenAIProvider
from grammar_checker.providers.router import ProviderRouter
from grammar_checker.providers.test_provider import TestProvider
from grammar_checker.rate_limiter import RateLimiter
from grammar_checker.routes import grammar, health, internal, meta

logger = logging.getLogger(__name__)


def _build_providers(settings: Settings) -> list[GrammarProvider]:
    """In configured priority order: OpenAI first, Gemini as backup."""
    if settings.provider_mode == "test":
        return [TestProvider()]
    providers: list[GrammarProvider] = []
    if settings.openai_api_key is not None:
        providers.append(
            OpenAIProvider(
                api_key=settings.openai_api_key.get_secret_value(),
                model=settings.openai_model,
                timeout_seconds=settings.openai_timeout_seconds,
            )
        )
    if settings.gemini_api_key is not None:
        providers.append(
            GeminiProvider(
                api_key=settings.gemini_api_key.get_secret_value(),
                model=settings.gemini_model,
                timeout_seconds=settings.gemini_timeout_seconds,
            )
        )
    return providers


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = get_settings()
    configure_logging(settings.log_level)
    app.state.settings = settings

    redis_client: Redis | None = None
    try:
        redis_client = Redis.from_url(settings.redis_url, socket_connect_timeout=2.0)
        await redis_client.ping()
    except Exception as exc:
        # Rate limiting and breakers degrade to in-memory / fail-open.
        log_event_error(logger, "grammar.redis.unavailable", exc, degraded=True)
        redis_client = None
    app.state.redis = redis_client

    providers = _build_providers(settings)
    breakers: dict[str, CircuitBreaker] = {
        provider.name: CircuitBreaker(
            provider.name,
            redis_client,
            failure_threshold=settings.circuit_breaker_failure_threshold,
            cooldown_seconds=settings.circuit_breaker_cooldown_seconds,
        )
        for provider in providers
    }
    known_names = {"openai", "gemini", "test"}
    for name in known_names:
        metrics.PROVIDER_CONFIGURED.labels(provider=name).set(
            1 if any(p.name == name for p in providers) else 0
        )
    router = ProviderRouter(providers, breakers, max_attempts=settings.provider_max_attempts)
    app.state.correction_index = CorrectionIndex()
    app.state.orchestrator = Orchestrator(
        router,
        settings.correction_id_secret.get_secret_value().encode("utf-8"),
        app.state.correction_index,
    )
    app.state.database = Database(settings.database_url)
    app.state.feedback_repository = FeedbackRepository(app.state.database)
    app.state.rate_limiter = RateLimiter(
        redis_client,
        per_minute=settings.rate_limit_per_minute,
        per_day=settings.rate_limit_per_day,
    )
    log_event(
        logger,
        "grammar.app.started",
        version=__version__,
        env=settings.env,
        provider_mode=settings.provider_mode,
        providers=[p.name for p in providers],
        redis="connected" if redis_client is not None else "unavailable",
    )
    try:
        yield
    finally:
        if redis_client is not None:
            await redis_client.aclose()
        await app.state.database.dispose()
        log_event(logger, "grammar.app.stopped")


def _error_response(request: Request, status: int, error: AppError) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "-")
    body = ErrorEnvelope(request_id=request_id, error=error.to_body())
    headers: dict[str, str] = {}
    retry_after = getattr(error, "retry_after_seconds", None)
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(status_code=status, content=body.model_dump(), headers=headers)


def _register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return _error_response(request, exc.status_code, exc)

    @app.exception_handler(ProviderError)
    async def handle_provider_error(request: Request, exc: ProviderError) -> JSONResponse:
        # Any provider error reaching the HTTP boundary is availability loss.
        # The failure class is safe metadata; the SDK message never leaves.
        log_event(
            logger,
            "grammar.request.provider_error",
            failure_class=exc.failure_class.value,
        )
        return _error_response(
            request,
            503,
            ProviderUnavailableError("The grammar service is temporarily unavailable."),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Only location + message leave the process; input values never do.
        issues = [
            {
                "loc": [str(part) for part in issue.get("loc", [])],
                "msg": issue.get("msg", ""),
            }
            for issue in exc.errors()
        ][:20]
        error = AppError("The request payload is invalid.", details={"issues": issues})
        error.status_code = 422
        error.code = ErrorCode.VALIDATION_ERROR
        return _error_response(request, 422, error)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            code = ErrorCode.NOT_FOUND
        elif exc.status_code == 405:
            code = ErrorCode.METHOD_NOT_ALLOWED
        else:
            code = ErrorCode.INTERNAL_ERROR
        message = exc.detail if isinstance(exc.detail, str) else "Request failed."
        error = AppError(message)
        error.status_code = exc.status_code
        error.code = code
        return _error_response(request, exc.status_code, error)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        # Last-resort handler: sanitized response; detail only in logs.
        log_event_error(logger, "grammar.request.unhandled", exc)
        return _error_response(request, 500, AppError("An unexpected error occurred."))


def create_app() -> FastAPI:
    app = FastAPI(
        title="neenja-ai-grammar-checker-backend",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    _register_exception_handlers(app)

    settings: Settings = get_settings()
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["content-type", "x-request-id"],
            expose_headers=["x-request-id"],
        )
    # Execution order is outermost-last-added: metrics > request context >
    # body limit > security headers > routing.
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(BodyLimitMiddleware, max_body_bytes=settings.max_body_bytes)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(MetricsMiddleware)

    app.include_router(health.router)
    app.include_router(meta.router)
    app.include_router(grammar.router)
    app.include_router(internal.router)
    return app


app = create_app()
