"""Provider router with bounded retry and failover.

Order is always the configured priority: OpenAI first; Gemini is contacted
only when OpenAI fails with a retryable class (timeout, network, rate
limit, 5xx, or structured-output validation failure after its in-provider
retry) or while the OpenAI circuit is open. Auth/config failures are not
retried against the same provider, are surfaced in metrics/health, and do
route to the backup so users stay online. Every attempt is measured; raw
provider output is never logged.
"""

import asyncio
import logging
import random
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from grammar_checker.logging_setup import log_event
from grammar_checker.obs import metrics
from grammar_checker.providers.base import (
    FailureClass,
    GrammarProvider,
    ProviderCheckRequest,
    ProviderCheckResult,
    ProviderError,
)

logger = logging.getLogger(__name__)

_BACKOFF_BASE_SECONDS = 0.25
_BACKOFF_JITTER_SECONDS = 0.15


class CircuitBreakerLike(Protocol):
    """Breaker surface the router relies on (see providers.circuit_breaker)."""

    async def before_call(self) -> bool: ...

    async def record_success(self) -> None: ...

    async def record_failure(self) -> None: ...


@dataclass(frozen=True)
class AttemptRecord:
    provider: str
    model: str
    attempt: int
    failure_class: str | None


@dataclass(frozen=True)
class RouterOutcome:
    result: ProviderCheckResult
    attempts: tuple[AttemptRecord, ...]
    fell_back: bool

    @property
    def provider(self) -> str:
        return self.result.provider

    @property
    def model(self) -> str:
        return self.result.model


class AllProvidersFailedError(ProviderError):
    """Both configured providers failed; mapped to HTTP 503 upstream."""

    def __init__(self, attempts: tuple[AttemptRecord, ...]) -> None:
        super().__init__(
            "The grammar service is temporarily unavailable.",
            FailureClass.UNKNOWN,
        )
        self.attempts = attempts


class ProviderRouter:
    def __init__(
        self,
        providers: list[GrammarProvider],
        breakers: Mapping[str, CircuitBreakerLike],
        max_attempts: int,
    ) -> None:
        """``breakers`` maps provider name to a circuit-breaker-like object
        exposing ``before_call``, ``record_success``, ``record_failure``."""
        self._providers = providers
        self._breakers = breakers
        self._max_attempts = max_attempts

    async def check(self, request: ProviderCheckRequest) -> RouterOutcome:
        attempts: list[AttemptRecord] = []
        for index, provider in enumerate(self._providers):
            if not provider.configured:
                log_event(
                    logger,
                    "grammar.provider.misconfigured",
                    provider=provider.name,
                )
                continue
            breaker = self._breakers.get(provider.name)
            if breaker is not None and not await breaker.before_call():
                log_event(logger, "grammar.provider.circuit_open", provider=provider.name)
                attempts.append(AttemptRecord(provider.name, provider.model, 0, "circuit_open"))
                continue
            result = await self._try_provider(provider, request, attempts)
            if result is not None:
                await self._record_success(breaker)
                return RouterOutcome(
                    result=result,
                    attempts=tuple(attempts),
                    fell_back=index > 0,
                )
            await self._record_failure(breaker)
            if index < len(self._providers) - 1:
                metrics.PROVIDER_FALLBACK_TOTAL.labels(
                    from_provider=provider.name,
                    to_provider=self._providers[index + 1].name,
                ).inc()
                log_event(
                    logger,
                    "grammar.provider.fallback",
                    from_provider=provider.name,
                    to_provider=self._providers[index + 1].name,
                )
        raise AllProvidersFailedError(tuple(attempts))

    async def _try_provider(
        self,
        provider: GrammarProvider,
        request: ProviderCheckRequest,
        attempts: list[AttemptRecord],
    ) -> ProviderCheckResult | None:
        for attempt in range(1, self._max_attempts + 1):
            started = time.perf_counter()
            try:
                result = await provider.check(request)
                self._validate_result(result, request)
            except ProviderError as exc:
                latency = time.perf_counter() - started
                metrics.PROVIDER_LATENCY.labels(provider=provider.name, outcome="error").observe(
                    latency
                )
                metrics.PROVIDER_ERRORS_TOTAL.labels(
                    provider=provider.name, failure_class=exc.failure_class.value
                ).inc()
                attempts.append(
                    AttemptRecord(provider.name, provider.model, attempt, exc.failure_class.value)
                )
                log_event(
                    logger,
                    "grammar.provider.attempt_failed",
                    provider=provider.name,
                    attempt=attempt,
                    failure_class=exc.failure_class.value,
                    retryable=exc.retryable,
                )
                if not exc.retryable or attempt >= self._max_attempts:
                    return None
                await asyncio.sleep(
                    _BACKOFF_BASE_SECONDS * (2 ** (attempt - 1))
                    + random.uniform(0, _BACKOFF_JITTER_SECONDS)
                )
                continue
            metrics.PROVIDER_LATENCY.labels(provider=provider.name, outcome="success").observe(
                time.perf_counter() - started
            )
            return result
        return None

    def _validate_result(self, result: ProviderCheckResult, request: ProviderCheckRequest) -> None:
        """Reject malformed results before guards ever see them."""
        known = {segment.segment_id for segment in request.segments}
        seen: set[str] = set()
        for finding in result.findings:
            if finding.segment_id not in known or finding.segment_id in seen:
                raise ProviderError(
                    "The provider referenced unknown segments.",
                    FailureClass.INVALID_OUTPUT,
                )
            seen.add(finding.segment_id)
            if any(not edit.original or edit.replacement is None for edit in finding.edits):
                raise ProviderError(
                    "The provider returned malformed edits.",
                    FailureClass.INVALID_OUTPUT,
                )
        missing = [s.segment_id for s in request.segments if s.segment_id not in seen]
        if missing and request.segments and not seen:
            # A provider that answers nothing at all is unusable output.
            raise ProviderError("The provider returned no segments.", FailureClass.INVALID_OUTPUT)

    async def _record_success(self, breaker: CircuitBreakerLike | None) -> None:
        if breaker is not None:
            await breaker.record_success()

    async def _record_failure(self, breaker: CircuitBreakerLike | None) -> None:
        if breaker is not None:
            await breaker.record_failure()
