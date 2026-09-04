"""ASGI/HTTP middleware: request correlation, metrics, body cap, headers.

None of these ever read or log request body content; the body-size cap
inspects only message lengths.
"""

import time
import uuid
from collections.abc import Awaitable, Callable

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from grammar_checker.config import Settings
from grammar_checker.errors import ErrorEnvelope, PayloadTooLargeError
from grammar_checker.logging_setup import request_id_var
from grammar_checker.obs import metrics

RouteHandler = Callable[[Scope, Receive, Send], Awaitable[None]]


class RequestContextMiddleware:
    """Assign a request ID (honoring an inbound X-Request-ID) and echo it back."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        inbound = headers.get("x-request-id", "")
        request_id = inbound if inbound.strip() else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        scope.setdefault("state", {})
        scope["state"]["request_id"] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            request_id_var.reset(token)


class BodyLimitMiddleware:
    """Reject oversized request bodies before they are ever read into memory."""

    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        declared = headers.get("content-length")
        if declared and not declared.isdigit():
            await self._reject(scope, receive, send)
            return
        if declared and int(declared) > self.max_body_bytes:
            await self._reject(scope, receive, send)
            return
        # Also enforce while streaming in case no length was declared.
        received = 0

        async def receive_limited() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    await self._reject(scope, receive, send)
                    raise _BodyLimitExceeded()
            return message

        try:
            await self.app(scope, receive_limited, send)
        except _BodyLimitExceeded:
            return

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        error = PayloadTooLargeError(
            "Request body exceeds the allowed size.",
            details={"max_body_bytes": self.max_body_bytes},
        )
        envelope = ErrorEnvelope(
            request_id=scope.get("state", {}).get("request_id", "-"),
            error=error.to_body(),
        ).model_dump_json()
        await send(
            {
                "type": "http.response.start",
                "status": error.status_code,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": envelope.encode()})


class _BodyLimitExceeded(Exception):
    """Internal control-flow signal after a rejection has already been sent."""


class MetricsMiddleware:
    """Request count and latency by route template, method, and status."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        status_holder = {"status": 500}

        async def send_capture(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_capture)
        finally:
            route = _route_template(scope)
            method = scope.get("method", "-")
            status = str(status_holder["status"])
            metrics.HTTP_REQUESTS_TOTAL.labels(route=route, method=method, status=status).inc()
            metrics.HTTP_REQUEST_LATENCY.labels(route=route, method=method).observe(
                time.perf_counter() - started
            )


def _route_template(scope: Scope) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "unmatched"


class SecurityHeadersMiddleware:
    """Hardening headers on every response (TLS termination happens at the proxy)."""

    _HEADERS: tuple[tuple[str, str], ...] = (
        ("x-content-type-options", "nosniff"),
        ("x-frame-options", "DENY"),
        ("referrer-policy", "no-referrer"),
        ("cache-control", "no-store"),
        ("content-security-policy", "default-src 'none'; frame-ancestors 'none'"),
    )

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                for name, value in self._HEADERS:
                    message.setdefault("headers", []).append((name.encode(), value.encode()))
            await send(message)

        await self.app(scope, receive, send_with_headers)


def build_middleware_stack(app: ASGIApp, settings: Settings) -> ASGIApp:
    """Outermost first: metrics > request context > body limit > headers."""
    app = SecurityHeadersMiddleware(app)
    app = BodyLimitMiddleware(app, settings.max_body_bytes)
    app = RequestContextMiddleware(app)
    app = MetricsMiddleware(app)
    return app
