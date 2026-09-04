"""Gemini provider (BACKUP) using the official google-genai SDK.

Same contract as the OpenAI provider: structured output against the shared
:class:`LLMCheckResult` schema (``response_schema``), translated into the
provider-agnostic :class:`ProviderCheckResult`. SDK exceptions never
propagate - they become sanitized :class:`ProviderError` subclasses.
"""

import asyncio
import json
from typing import Any

from google import genai
from google.genai import types
from pydantic import ValidationError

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


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_seconds: float,
    ) -> None:
        self.model = model
        self._timeout = timeout_seconds
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
        )

    @property
    def configured(self) -> bool:
        return True

    async def check(self, request: ProviderCheckRequest) -> ProviderCheckResult:
        config = types.GenerateContentConfig(
            system_instruction=build_system_prompt(request),
            response_mime_type="application/json",
            response_schema=LLMCheckResult,
            temperature=0.1,
        )
        try:
            async with asyncio.timeout(self._timeout):
                response = await self._client.aio.models.generate_content(
                    model=self.model,
                    contents=build_user_content(request),
                    config=config,
                )
        except TimeoutError as exc:
            raise ProviderError("The backup provider timed out.", FailureClass.TIMEOUT) from exc
        except genai.errors.APIError as exc:
            raise _translate_genai_error(exc) from exc
        except Exception as exc:  # SDK exception taxonomy is incomplete
            raise ProviderError(
                "The backup provider request failed.", FailureClass.UNKNOWN
            ) from exc
        parsed = _parse_response(response)
        if parsed is None:
            raise ProviderError(
                "The backup provider returned an invalid structured output.",
                FailureClass.INVALID_OUTPUT,
            )
        return _to_result(self.model, parsed)


def _parse_response(response: Any) -> LLMCheckResult | None:
    """Prefer the SDK-parsed object; fall back to manual JSON validation."""
    parsed = getattr(response, "parsed", None)
    if isinstance(parsed, LLMCheckResult):
        return parsed
    text = getattr(response, "text", None)
    if not isinstance(text, str) or not text:
        return None
    try:
        return LLMCheckResult.model_validate(json.loads(text))
    except (json.JSONDecodeError, ValidationError):
        return None


def _translate_genai_error(exc: genai.errors.APIError) -> ProviderError:
    code = getattr(exc, "code", None) or 0
    if code == 429:
        return ProviderError("The backup provider is rate limited.", FailureClass.RATE_LIMIT)
    if code >= 500:
        return ProviderError("The backup provider had a server error.", FailureClass.SERVER)
    if code in (400, 401, 403, 404):
        return ProviderError(
            "The backup provider rejected the configuration or request.",
            FailureClass.AUTH,
        )
    return ProviderError("The backup provider request failed.", FailureClass.UNKNOWN)


def _to_result(model: str, parsed: LLMCheckResult) -> ProviderCheckResult:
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
    return ProviderCheckResult(provider="gemini", model=model, findings=findings)
