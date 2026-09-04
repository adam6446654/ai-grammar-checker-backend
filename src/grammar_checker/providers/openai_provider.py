"""OpenAI provider (PRIMARY) using the official SDK and the Responses API.

Structured Outputs via ``responses.parse(text_format=...)`` - the model is
forced into the :class:`LLMCheckResult` JSON Schema; no JSON is scraped from
prose. ``store=False`` keeps provider-side state off. Failures are translated
into sanitized :class:`ProviderError` subclasses; the SDK exception and any
response body never propagate.
"""

import asyncio
import logging
from typing import Any

import openai
from openai import AsyncOpenAI

from grammar_checker.providers.base import (
    FailureClass,
    ProviderCheckRequest,
    ProviderCheckResult,
    ProviderEdit,
    ProviderError,
    ProviderSegmentFinding,
)
from grammar_checker.providers.prompts import build_system_prompt, build_user_content
from grammar_checker.providers.schemas import LLMCheckResult

logger = logging.getLogger(__name__)


class OpenAIProvider:
    name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_seconds: float,
        reasoning_effort: str = "low",
    ) -> None:
        self.model = model
        self._reasoning_effort = reasoning_effort
        self._timeout = timeout_seconds
        # Retries are owned by the router, not the SDK.
        self._client = AsyncOpenAI(api_key=api_key, timeout=timeout_seconds, max_retries=0)

    @property
    def configured(self) -> bool:
        return True

    async def check(self, request: ProviderCheckRequest) -> ProviderCheckResult:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "instructions": build_system_prompt(request),
            "input": [{"role": "user", "content": build_user_content(request)}],
            "text_format": LLMCheckResult,
            "store": False,
        }
        if self._reasoning_effort:
            kwargs["reasoning"] = {"effort": self._reasoning_effort}
        try:
            async with asyncio.timeout(self._timeout):
                response = await self._client.responses.parse(**kwargs)
        except TimeoutError as exc:
            raise ProviderError("The primary provider timed out.", FailureClass.TIMEOUT) from exc
        except openai.APIConnectionError as exc:
            raise ProviderError(
                "Could not reach the primary provider.", FailureClass.NETWORK
            ) from exc
        except openai.APIStatusError as exc:
            raise _translate_status(exc.status_code) from exc
        except openai.OpenAIError as exc:
            raise ProviderError(
                "The primary provider request failed.", FailureClass.UNKNOWN
            ) from exc
        parsed = response.output_parsed
        if not isinstance(parsed, LLMCheckResult):
            raise ProviderError(
                "The primary provider returned an invalid structured output.",
                FailureClass.INVALID_OUTPUT,
            )
        return _to_result("openai", self.model, parsed)


def _to_result(provider: str, model: str, parsed: LLMCheckResult) -> ProviderCheckResult:
    findings = tuple(
        ProviderSegmentFinding(
            segment_id=segment.id,
            corrected_text=segment.corrected_text,
            edits=tuple(
                ProviderEdit(
                    original=edit.original,
                    replacement=edit.replacement,
                    category=edit.category,
                    explanation=edit.explanation,
                    rule_id=edit.rule_id,
                )
                for edit in segment.edits
            ),
        )
        for segment in parsed.segments
    )
    return ProviderCheckResult(provider=provider, model=model, findings=findings)


def _translate_status(status_code: int) -> ProviderError:
    """Map an HTTP status to a sanitized failure class."""
    if status_code == 429:
        return ProviderError("The primary provider is rate limited.", FailureClass.RATE_LIMIT)
    if status_code >= 500:
        return ProviderError("The primary provider had a server error.", FailureClass.SERVER)
    return ProviderError(
        "The primary provider rejected the configuration or request.",
        FailureClass.AUTH,
    )
