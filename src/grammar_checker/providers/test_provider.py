"""Deterministic in-process provider for PROVIDER_MODE=test.

This is not a fake success machine: it exercises the full production
pipeline (segmentation, guards, diff, serialization) without network or
credentials, applying a small scripted set of real corrections. It is
selected only when explicitly configured, which keeps local smoke tests and
CI honest without touching paid APIs.
"""

from grammar_checker.providers.base import (
    ProviderCheckRequest,
    ProviderCheckResult,
    ProviderEdit,
    ProviderSegmentFinding,
)
from grammar_checker.schemas.enums import CorrectionCategory

# Scripted fixes applied wherever present, mirroring what a well-behaved
# model would claim for common grammar errors.
_SCRIPTED: tuple[tuple[str, str, CorrectionCategory, str], ...] = (
    ("teh ", "the ", CorrectionCategory.SPELLING, "Misspelling of 'the'."),
    ("recieve", "receive", CorrectionCategory.SPELLING, "'i' before 'e' except after 'c'."),
    ("definately", "definitely", CorrectionCategory.SPELLING, "Common misspelling."),
    ("they was", "they were", CorrectionCategory.GRAMMAR, "Subject-verb agreement."),
    ("They was", "They were", CorrectionCategory.GRAMMAR, "Subject-verb agreement."),
    ("he don't", "he doesn't", CorrectionCategory.GRAMMAR, "Subject-verb agreement."),
    ("  ", " ", CorrectionCategory.PUNCTUATION, "Double space."),
)


class TestProvider:
    name = "test"

    def __init__(self) -> None:
        self.model = "deterministic-test-model"

    @property
    def configured(self) -> bool:
        return True

    async def check(self, request: ProviderCheckRequest) -> ProviderCheckResult:
        findings: list[ProviderSegmentFinding] = []
        for segment in request.segments:
            text = segment.text
            edits: list[ProviderEdit] = []
            corrected = text
            for original, replacement, category, explanation in _SCRIPTED:
                if original in text:
                    corrected = corrected.replace(original, replacement)
                    edits.append(
                        ProviderEdit(
                            original=original,
                            replacement=replacement,
                            category=category,
                            explanation=explanation,
                        )
                    )
            findings.append(
                ProviderSegmentFinding(
                    segment_id=segment.segment_id,
                    corrected_text=corrected,
                    edits=tuple(edits),
                )
            )
        return ProviderCheckResult(provider=self.name, model=self.model, findings=tuple(findings))
