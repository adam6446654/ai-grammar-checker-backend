"""OpenAI provider: SDK seam stubbed; failures translate to sanitized classes."""

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from grammar_checker.providers.base import FailureClass, ProviderError
from grammar_checker.providers.openai_provider import OpenAIProvider, _translate_status
from grammar_checker.providers.schemas import LLMCheckResult, LLMSegmentEdit, LLMSegmentResult
from tests.unit.provider_fixtures import check_request, status_error


class _ResponsesStub:
    def __init__(self, outcome: Any) -> None:
        self._outcome = outcome
        self.kwargs: dict[str, Any] | None = None

    async def parse(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def _provider(outcome: Any) -> tuple[OpenAIProvider, _ResponsesStub]:
    provider = OpenAIProvider(api_key="sk-test-dummy", model="gpt-5.6-luna", timeout_seconds=5)
    stub = _ResponsesStub(outcome)
    provider._client = SimpleNamespace(responses=stub)  # type: ignore[assignment]
    return provider, stub


def _parsed() -> LLMCheckResult:
    return LLMCheckResult(
        segments=[
            LLMSegmentResult(
                id="seg-0001",
                corrected_text="The cat sat.",
                edits=[
                    LLMSegmentEdit(
                        original="Teh",
                        replacement="The",
                        category="spelling",
                        explanation="Misspelling.",
                        rule_id="spelling",
                    )
                ],
            )
        ]
    )


def test_success_returns_provider_agnostic_result() -> None:
    provider, stub = _provider(SimpleNamespace(output_parsed=_parsed()))
    result = asyncio.run(provider.check(check_request()))
    assert result.provider == "openai"
    assert result.model == "gpt-5.6-luna"
    finding = result.findings[0]
    assert finding.segment_id == "seg-0001"
    assert finding.corrected_text == "The cat sat."
    edit = finding.edits[0]
    assert (edit.original, edit.replacement) == ("Teh", "The")
    # Structured Outputs request shape.
    assert stub.kwargs is not None
    assert stub.kwargs["text_format"] is LLMCheckResult
    assert stub.kwargs["store"] is False


def test_timeout_maps_to_timeout_class() -> None:
    provider, _ = _provider(TimeoutError())
    with pytest.raises(ProviderError) as excinfo:
        asyncio.run(provider.check(check_request()))
    assert excinfo.value.failure_class is FailureClass.TIMEOUT


def test_rate_limit_status_maps_to_rate_limit_class() -> None:
    provider, _ = _provider(status_error(429))
    with pytest.raises(ProviderError) as excinfo:
        asyncio.run(provider.check(check_request()))
    assert excinfo.value.failure_class is FailureClass.RATE_LIMIT


def test_server_status_maps_to_server_class() -> None:
    provider, _ = _provider(status_error(503))
    with pytest.raises(ProviderError) as excinfo:
        asyncio.run(provider.check(check_request()))
    assert excinfo.value.failure_class is FailureClass.SERVER


def test_auth_status_maps_to_auth_class() -> None:
    provider, _ = _provider(status_error(401))
    with pytest.raises(ProviderError) as excinfo:
        asyncio.run(provider.check(check_request()))
    assert excinfo.value.failure_class is FailureClass.AUTH
    assert not excinfo.value.retryable


def test_non_parsed_output_rejected() -> None:
    provider, _ = _provider(SimpleNamespace(output_parsed=None))
    with pytest.raises(ProviderError) as excinfo:
        asyncio.run(provider.check(check_request()))
    assert excinfo.value.failure_class is FailureClass.INVALID_OUTPUT


def test_translate_status_pure_mapping() -> None:
    assert _translate_status(429).failure_class is FailureClass.RATE_LIMIT
    assert _translate_status(500).failure_class is FailureClass.SERVER
    assert _translate_status(401).failure_class is FailureClass.AUTH
    assert _translate_status(403).failure_class is FailureClass.AUTH
