"""Provider contract.

A provider turns segments into corrected segments. Provider SDK objects,
exception types, and wire formats must stop at each provider module's
boundary - the rest of the application only ever sees
:class:`ProviderCheckResult` and :class:`ProviderError` subclasses carrying
a ``failure_class`` from the closed set in :class:`FailureClass`, which is
what metrics and failover decisions key on.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from grammar_checker.schemas.enums import CheckMode, CorrectionCategory, WritingIntent


class FailureClass(StrEnum):
    """Safe, closed-set classification of provider failures for metrics."""

    TIMEOUT = "timeout"
    NETWORK = "network"
    RATE_LIMIT = "rate_limit"
    SERVER = "server"
    AUTH = "auth"
    INVALID_OUTPUT = "invalid_output"
    UNKNOWN = "unknown"

    @property
    def retryable(self) -> bool:
        """Auth/config faults are never retried; transient classes are."""
        return self in {
            FailureClass.TIMEOUT,
            FailureClass.NETWORK,
            FailureClass.RATE_LIMIT,
            FailureClass.SERVER,
            FailureClass.INVALID_OUTPUT,
        }


class ProviderError(Exception):
    """Base for provider failures with a sanitized, non-content message."""

    def __init__(self, message: str, failure_class: FailureClass) -> None:
        super().__init__(message)
        self.failure_class = failure_class

    @property
    def retryable(self) -> bool:
        return self.failure_class.retryable


@dataclass(frozen=True)
class ProviderEdit:
    """One correction claim returned by a provider for a segment."""

    original: str
    replacement: str
    category: CorrectionCategory
    explanation: str
    rule_id: str = ""


@dataclass(frozen=True)
class ProviderSegmentFinding:
    segment_id: str
    corrected_text: str
    edits: tuple[ProviderEdit, ...] = ()


@dataclass(frozen=True)
class ProviderSegmentRequest:
    segment_id: str
    text: str


@dataclass(frozen=True)
class ProviderCheckRequest:
    """Everything a provider needs, already resolved to concrete values."""

    segments: tuple[ProviderSegmentRequest, ...]
    mode: CheckMode
    language_name: str
    language_guidance: str
    dialect: str
    intent: WritingIntent
    target_tone: str | None = None
    protected_terms: tuple[str, ...] = ()
    style_rules: tuple[str, ...] = ()
    # Set on the single VoiceLock retry to force minimal-edit behavior.
    extra_instruction: str | None = None


@dataclass(frozen=True)
class ProviderCheckResult:
    """Provider-agnostic outcome. SDK types never cross this boundary."""

    provider: str
    model: str
    findings: tuple[ProviderSegmentFinding, ...] = field(default_factory=tuple)


class GrammarProvider(Protocol):
    """Interface every provider (OpenAI, Gemini, test doubles) implements."""

    name: str
    model: str

    @property
    def configured(self) -> bool: ...

    async def check(self, request: ProviderCheckRequest) -> ProviderCheckResult: ...
