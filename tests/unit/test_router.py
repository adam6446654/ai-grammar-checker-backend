"""Provider router: bounded retry, failover order, malformed-output rejection."""

import asyncio
from typing import Any, cast

import pytest

from grammar_checker.providers.base import (
    FailureClass,
    GrammarProvider,
    ProviderCheckRequest,
    ProviderCheckResult,
    ProviderEdit,
    ProviderError,
    ProviderSegmentFinding,
    ProviderSegmentRequest,
)
from grammar_checker.providers.router import AllProvidersFailedError, ProviderRouter
from grammar_checker.schemas.enums import CheckMode, CorrectionCategory, WritingIntent


class FakeBreaker:
    def __init__(self, open_: bool = False) -> None:
        self.open = open_
        self.successes = 0
        self.failures = 0

    async def before_call(self) -> bool:
        return not self.open

    async def record_success(self) -> None:
        self.successes += 1

    async def record_failure(self) -> None:
        self.failures += 1


class StubProvider:
    def __init__(
        self,
        name: str,
        behaviors: list[Any],
        *,
        model: str = "stub-model",
        configured: bool = True,
    ) -> None:
        self.name = name
        self.model = model
        self.configured = configured
        self._behaviors: list[Any] = list(behaviors)
        self._last: Any = behaviors[-1] if behaviors else None
        self.calls = 0

    async def check(self, request: ProviderCheckRequest) -> ProviderCheckResult:
        self.calls += 1
        behavior = self._behaviors.pop(0) if self._behaviors else self._last
        if isinstance(behavior, Exception):
            raise behavior
        return cast(ProviderCheckResult, behavior)


def _request() -> ProviderCheckRequest:
    return ProviderCheckRequest(
        segments=(ProviderSegmentRequest("seg-0001", "Teh cat sat."),),
        mode=CheckMode.GRAMMAR_ONLY,
        language_name="en-US",
        language_guidance="",
        dialect="en-US",
        intent=WritingIntent.GENERAL,
    )


def _ok(name: str, segment_id: str = "seg-0001") -> ProviderCheckResult:
    return ProviderCheckResult(
        provider=name,
        model="stub-model",
        findings=(
            ProviderSegmentFinding(
                segment_id=segment_id,
                corrected_text="The cat sat.",
                edits=(
                    ProviderEdit(
                        original="Teh",
                        replacement="The",
                        category=CorrectionCategory.SPELLING,
                        explanation="Spelling.",
                    ),
                ),
            ),
        ),
    )


@pytest.fixture(autouse=True)
def _fast_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _noop(seconds: float) -> None:  # pragma: no cover - trivial
        return None

    monkeypatch.setattr("asyncio.sleep", _noop)


def test_success_on_primary_no_fallback() -> None:
    breaker = FakeBreaker()
    primary = StubProvider("openai", [_ok("openai")])
    outcome = asyncio.run(
        ProviderRouter([primary, StubProvider("gemini", [])], {"openai": breaker}, 2).check(
            _request()
        )
    )
    assert outcome.provider == "openai"
    assert not outcome.fell_back
    assert primary.calls == 1
    assert breaker.successes == 1 and breaker.failures == 0


def test_retryable_failure_falls_back_to_backup() -> None:
    primary = StubProvider(
        "openai",
        [ProviderError("rate limited", FailureClass.RATE_LIMIT), _ok("openai")],
    )
    outcome = asyncio.run(
        ProviderRouter([primary, StubProvider("gemini", [])], {}, 2).check(_request())
    )
    assert outcome.provider == "openai"
    assert primary.calls == 2  # retried in place before any fallback


def test_exhausted_retries_fall_back() -> None:
    primary = StubProvider(
        "openai",
        [ProviderError("boom", FailureClass.SERVER), ProviderError("boom", FailureClass.SERVER)],
    )
    backup = StubProvider("gemini", [_ok("gemini")])
    outcome = asyncio.run(ProviderRouter([primary, backup], {}, 2).check(_request()))
    assert outcome.provider == "gemini"
    assert outcome.fell_back
    assert primary.calls == 2


def test_auth_failure_not_retried_but_still_falls_back() -> None:
    primary = StubProvider("openai", [ProviderError("bad key", FailureClass.AUTH)])
    backup = StubProvider("gemini", [_ok("gemini")])
    outcome = asyncio.run(ProviderRouter([primary, backup], {}, 2).check(_request()))
    assert outcome.provider == "gemini"
    assert primary.calls == 1


def test_all_providers_fail() -> None:
    providers: list[GrammarProvider] = [
        StubProvider("openai", [ProviderError("x", FailureClass.NETWORK)]),
        StubProvider("gemini", [ProviderError("y", FailureClass.TIMEOUT)]),
    ]
    with pytest.raises(AllProvidersFailedError) as excinfo:
        asyncio.run(ProviderRouter(providers, {}, 2).check(_request()))
    assert {record.provider for record in excinfo.value.attempts} == {"openai", "gemini"}


def test_open_circuit_skips_provider() -> None:
    breaker = FakeBreaker(open_=True)
    backup = StubProvider("gemini", [_ok("gemini")])
    outcome = asyncio.run(
        ProviderRouter(
            [StubProvider("openai", [_ok("openai")]), backup],
            {"openai": breaker},
            2,
        ).check(_request())
    )
    assert outcome.provider == "gemini"
    assert outcome.attempts[0].failure_class == "circuit_open"
    assert outcome.attempts[0].attempt == 0


def test_unconfigured_provider_is_skipped() -> None:
    unconfigured = StubProvider("openai", [_ok("openai")], configured=False)
    backup = StubProvider("gemini", [_ok("gemini")])
    outcome = asyncio.run(ProviderRouter([unconfigured, backup], {}, 2).check(_request()))
    assert outcome.provider == "gemini"
    assert unconfigured.calls == 0


def test_unknown_segment_id_rejected_as_invalid_output() -> None:
    primary = StubProvider("openai", [_ok("openai", segment_id="seg-9999")])
    with pytest.raises(AllProvidersFailedError) as excinfo:
        asyncio.run(ProviderRouter([primary], {}, 2).check(_request()))
    assert all(
        record.failure_class == FailureClass.INVALID_OUTPUT.value
        for record in excinfo.value.attempts
    )
    assert primary.calls == 2


def test_duplicate_findings_rejected() -> None:
    duplicated = ProviderCheckResult(
        provider="openai",
        model="stub-model",
        findings=(
            ProviderSegmentFinding(segment_id="seg-0001", corrected_text="A"),
            ProviderSegmentFinding(segment_id="seg-0001", corrected_text="B"),
        ),
    )
    primary = StubProvider("openai", [duplicated, duplicated])
    with pytest.raises(AllProvidersFailedError):
        asyncio.run(ProviderRouter([primary], {}, 2).check(_request()))


def test_malformed_edit_rejected() -> None:
    malformed = ProviderCheckResult(
        provider="openai",
        model="stub-model",
        findings=(
            ProviderSegmentFinding(
                segment_id="seg-0001",
                corrected_text="x",
                edits=(
                    ProviderEdit(
                        original="",
                        replacement="x",
                        category=CorrectionCategory.GRAMMAR,
                        explanation="",
                    ),
                ),
            ),
        ),
    )
    primary = StubProvider("openai", [malformed, malformed])
    with pytest.raises(AllProvidersFailedError):
        asyncio.run(ProviderRouter([primary], {}, 2).check(_request()))
