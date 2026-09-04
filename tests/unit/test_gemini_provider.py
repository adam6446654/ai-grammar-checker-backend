"""Gemini provider: response parsing, error translation, SDK seam stubbed."""

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from google import genai

from grammar_checker.providers.base import FailureClass, ProviderError
from grammar_checker.providers.gemini_provider import (
    GeminiProvider,
    _parse_response,
    _translate_genai_error,
)
from grammar_checker.providers.schemas import LLMCheckResult, LLMSegmentEdit, LLMSegmentResult
from tests.unit.provider_fixtures import check_request


def _api_error(code: int) -> genai.errors.APIError:
    return genai.errors.APIError(code, {}, None)


class _GenerateStub:
    def __init__(self, outcome: Any) -> None:
        self._outcome = outcome
        self.kwargs: dict[str, Any] | None = None

    async def generate_content(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def _provider(outcome: Any) -> tuple[GeminiProvider, _GenerateStub]:
    provider = GeminiProvider(api_key="test-key", model="gemini-3.5-flash-lite", timeout_seconds=5)
    stub = _GenerateStub(outcome)
    provider._client = SimpleNamespace(  # type: ignore[assignment]
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=stub.generate_content))
    )
    return provider, stub


def _parsed() -> LLMCheckResult:
    return LLMCheckResult(
        segments=[
            LLMSegmentResult(
                id="seg-0001",
                corrected_text="The cat sat.",
                edits=[
                    LLMSegmentEdit(
                        original="Teh", replacement="The", category="spelling", explanation="Typo."
                    )
                ],
            )
        ]
    )


def test_success_via_sdk_parsed_object() -> None:
    provider, stub = _provider(SimpleNamespace(parsed=_parsed(), text=None))
    result = asyncio.run(provider.check(check_request()))
    assert result.provider == "gemini"
    assert result.findings[0].segment_id == "seg-0001"
    assert stub.kwargs is not None
    assert stub.kwargs["config"].response_schema is LLMCheckResult
    assert stub.kwargs["config"].response_mime_type == "application/json"


def test_success_via_json_text_fallback() -> None:
    payload = json.dumps(_parsed().model_dump(mode="json"))
    provider, _ = _provider(SimpleNamespace(parsed=None, text=payload))
    result = asyncio.run(provider.check(check_request()))
    assert result.findings[0].corrected_text == "The cat sat."


def test_unparseable_text_is_invalid_output() -> None:
    provider, _ = _provider(SimpleNamespace(parsed=None, text="not json {"))
    with pytest.raises(ProviderError) as excinfo:
        asyncio.run(provider.check(check_request()))
    assert excinfo.value.failure_class is FailureClass.INVALID_OUTPUT


def test_timeout_maps_to_timeout_class() -> None:
    provider, _ = _provider(TimeoutError())
    with pytest.raises(ProviderError) as excinfo:
        asyncio.run(provider.check(check_request()))
    assert excinfo.value.failure_class is FailureClass.TIMEOUT


def test_generic_exception_maps_to_unknown() -> None:
    provider, _ = _provider(RuntimeError("surprise"))
    with pytest.raises(ProviderError) as excinfo:
        asyncio.run(provider.check(check_request()))
    assert excinfo.value.failure_class is FailureClass.UNKNOWN


def test_parse_response_pure_function() -> None:
    assert _parse_response(SimpleNamespace(parsed=_parsed())) is not None
    assert _parse_response(SimpleNamespace(parsed=None, text="")) is None
    assert _parse_response(SimpleNamespace(parsed=None, text="{bad")) is None
    assert _parse_response(SimpleNamespace(parsed=42, text=None)) is None


def test_translate_genai_error_mapping() -> None:
    assert _translate_genai_error(_api_error(429)).failure_class is FailureClass.RATE_LIMIT
    assert _translate_genai_error(_api_error(500)).failure_class is FailureClass.SERVER
    assert _translate_genai_error(_api_error(403)).failure_class is FailureClass.AUTH
    assert _translate_genai_error(_api_error(0)).failure_class is FailureClass.UNKNOWN
