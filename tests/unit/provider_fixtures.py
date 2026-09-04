"""Shared provider-test helpers: a canonical request and SDK error builders."""

from typing import Any, cast

import httpx
import openai

from grammar_checker.providers.base import (
    ProviderCheckRequest,
    ProviderSegmentRequest,
)
from grammar_checker.schemas.enums import CheckMode, WritingIntent


def check_request() -> ProviderCheckRequest:
    return ProviderCheckRequest(
        segments=(ProviderSegmentRequest("seg-0001", "Teh cat sat."),),
        mode=CheckMode.GRAMMAR_ONLY,
        language_name="English",
        language_guidance="",
        dialect="en-US",
        intent=WritingIntent.GENERAL,
    )


def status_error(status_code: int) -> openai.APIStatusError:
    """Build a real openai.APIStatusError without touching the network."""
    request = httpx.Request("POST", "https://api.openai.example/v1/responses")
    response = httpx.Response(status_code, request=request)
    return openai.APIStatusError("http error", response=cast(Any, response), body=None)
