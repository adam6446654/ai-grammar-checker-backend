"""Orchestrator: end-to-end pipeline invariants over a scripted provider."""

import asyncio
import re
from collections.abc import Callable
from typing import Any

from grammar_checker.correction_index import CorrectionIndex
from grammar_checker.orchestrator import Orchestrator
from grammar_checker.providers.base import (
    ProviderCheckRequest,
    ProviderCheckResult,
    ProviderEdit,
    ProviderSegmentFinding,
)
from grammar_checker.providers.router import ProviderRouter
from grammar_checker.schemas.enums import CheckMode, CorrectionCategory, ReviewLevel
from grammar_checker.schemas.requests import CheckRequest
from grammar_checker.text.diff import RawEdit, apply_edits

SECRET = b"orchestrator-test-secret"
_ID24 = re.compile(r"^[0-9a-f]{24}$")

Responder = Callable[[str, str], tuple[str, list[ProviderEdit]]]


def _edit(
    original: str,
    replacement: str,
    category: CorrectionCategory = CorrectionCategory.SPELLING,
) -> ProviderEdit:
    return ProviderEdit(
        original=original,
        replacement=replacement,
        category=category,
        explanation=f"{category.value} fix in unit test.",
    )


class ScriptedProvider:
    """Maps each segment's text to (corrected_text, edits) via a responder."""

    name = "scripted"
    model = "scripted-model"

    def __init__(self, responder: Responder) -> None:
        self._responder = responder
        self.calls = 0
        self.last_request: ProviderCheckRequest | None = None

    @property
    def configured(self) -> bool:
        return True

    async def check(self, request: ProviderCheckRequest) -> ProviderCheckResult:
        self.calls += 1
        self.last_request = request
        findings = [
            ProviderSegmentFinding(
                segment_id=segment.segment_id,
                corrected_text=corrected,
                edits=tuple(edits),
            )
            for segment in request.segments
            for corrected, edits in (self._responder(segment.text, segment.segment_id),)
        ]
        return ProviderCheckResult(provider=self.name, model=self.model, findings=tuple(findings))


def _scripted(mapping: dict[str, tuple[str, list[ProviderEdit]]]) -> ScriptedProvider:
    def responder(text: str, segment_id: str) -> tuple[str, list[ProviderEdit]]:
        return mapping.get(text, (text, []))

    return ScriptedProvider(responder)


def _run(provider: ScriptedProvider, text: str, **kwargs: Any) -> Any:
    request = CheckRequest(text=text, **kwargs)
    orchestrator = Orchestrator(ProviderRouter([provider], {}, 2), SECRET, CorrectionIndex())
    return asyncio.run(orchestrator.run(request, "req-test-1"))


def _raw_edits(response: Any) -> list[RawEdit]:
    return [RawEdit(c.start, c.end, c.original, c.replacement) for c in response.corrections]


def test_offsets_reconstruct_corrected_text() -> None:
    provider = _scripted({"Teh cat sat.": ("The cat sat.", [_edit("Teh", "The")])})
    response = _run(provider, "Teh cat sat.", mode=CheckMode.GRAMMAR_ONLY)

    assert response.corrected_text == "The cat sat."
    assert apply_edits("Teh cat sat.", _raw_edits(response)) == response.corrected_text
    assert len(response.corrections) == 1
    correction = response.corrections[0]
    assert (correction.start, correction.end) == (0, 3)
    assert "Teh cat sat."[correction.start : correction.end] == correction.original
    assert correction.category is CorrectionCategory.SPELLING
    assert correction.level is ReviewLevel.SAFE
    assert correction.meaning_guard is False
    assert correction.voicelock is False
    assert _ID24.match(correction.id)
    assert response.provider == "scripted"
    assert response.model == "scripted-model"
    assert response.change_ratio == 0.25


def test_no_findings_leave_text_unchanged() -> None:
    provider = _scripted({"Nothing wrong here.": ("Nothing wrong here.", [])})
    response = _run(provider, "Nothing wrong here.", mode=CheckMode.BALANCED)

    assert response.corrected_text == "Nothing wrong here."
    assert response.corrections == []
    assert response.dropped_corrections == 0
    assert response.degraded_segments == []
    assert [s.unchanged for s in response.segments] == [True]


def test_correction_ids_stable_and_metadata_registered() -> None:
    mapping = {"teh cat.": ("the cat.", [_edit("teh", "the")])}
    first = _run(_scripted(mapping), "teh cat.", mode=CheckMode.GRAMMAR_ONLY)
    second = _run(_scripted(mapping), "teh cat.", mode=CheckMode.GRAMMAR_ONLY)

    assert first.corrections[0].id == second.corrections[0].id
    assert _ID24.match(first.corrections[0].id)

    index = CorrectionIndex()
    orchestrator = Orchestrator(ProviderRouter([_scripted(mapping)], {}, 2), SECRET, index)
    asyncio.run(
        orchestrator.run(CheckRequest(text="teh cat.", mode=CheckMode.GRAMMAR_ONLY), "req-meta")
    )
    meta = index.lookup(first.corrections[0].id)
    assert meta is not None
    assert meta.provider == "scripted"
    assert meta.model == "scripted-model"
    assert meta.mode == "grammar_only"
    assert meta.category == "spelling"


def test_protected_span_claim_is_dropped() -> None:
    url = "https://example.com/a?q=1"
    text = f"See {url} now."
    provider = _scripted(
        {
            text: (
                text,
                [_edit(url, "https://evil.example.com/x", CorrectionCategory.CLARITY)],
            )
        }
    )
    response = _run(provider, text, mode=CheckMode.BALANCED)

    assert response.corrected_text == text
    assert response.corrections == []
    assert response.dropped_corrections == 1


def test_grammar_only_skips_subjective_categories() -> None:
    text = "The cat sat here."
    provider = _scripted(
        {text: (text, [_edit("sat here", "was seated there", CorrectionCategory.STYLE)])}
    )
    response = _run(provider, text, mode=CheckMode.GRAMMAR_ONLY)
    assert response.corrections == []
    assert response.corrected_text == text


def test_subjective_suggestion_is_optional_in_balanced() -> None:
    text = "The cat sat here."
    provider = _scripted(
        {
            text: (
                "The cat stayed here.",
                [_edit("sat", "stayed", CorrectionCategory.STYLE)],
            )
        }
    )
    response = _run(provider, text, mode=CheckMode.BALANCED)

    assert len(response.corrections) == 1
    correction = response.corrections[0]
    assert correction.category is CorrectionCategory.STYLE
    assert correction.level is ReviewLevel.OPTIONAL
    assert response.corrected_text == "The cat stayed here."


def test_meaning_violation_is_review_not_silent() -> None:
    text = "I have 3 apples."
    provider = _scripted(
        {
            text: (
                "I have apples.",
                [_edit("3 apples", "apples", CorrectionCategory.GRAMMAR)],
            )
        }
    )
    response = _run(provider, text, mode=CheckMode.GRAMMAR_ONLY)

    assert len(response.corrections) == 1
    correction = response.corrections[0]
    assert correction.level is ReviewLevel.REVIEW
    assert correction.meaning_guard is True
    assert response.corrected_text == "I have apples."
    assert apply_edits(text, _raw_edits(response)) == response.corrected_text


def test_voicelock_drops_contraction_expansion_in_grammar_only() -> None:
    text = "I don't know."
    provider = _scripted(
        {text: ("I do not know.", [_edit("don't", "do not", CorrectionCategory.GRAMMAR)])}
    )
    response = _run(provider, text, mode=CheckMode.GRAMMAR_ONLY)

    assert response.corrected_text == text
    assert response.corrections == []
    assert response.dropped_corrections == 1


def test_voicelock_flags_contraction_expansion_in_balanced() -> None:
    text = "I don't know."
    provider = _scripted(
        {text: ("I do not know.", [_edit("don't", "do not", CorrectionCategory.GRAMMAR)])}
    )
    response = _run(provider, text, mode=CheckMode.BALANCED)

    assert len(response.corrections) == 1
    correction = response.corrections[0]
    assert correction.voicelock is True
    assert correction.level is ReviewLevel.REVIEW
    assert response.corrected_text == "I do not know."


def test_invasive_rewrite_triggers_single_retry_then_demotion() -> None:
    text = "Teh cat sat here quietly."
    provider = _scripted(
        {
            text: (
                "The cat rested about quietly.",
                [
                    _edit("Teh", "The"),
                    _edit("sat here", "rested about", CorrectionCategory.GRAMMAR),
                ],
            )
        }
    )
    response = _run(provider, text, mode=CheckMode.GRAMMAR_ONLY)

    # One VoiceLock retry, never more. The rewrite ratio (15/30 = 0.50 against
    # the effective length floor) blows the 0.35 grammar_only budget.
    assert provider.calls == 2
    assert provider.last_request is not None
    assert provider.last_request.extra_instruction is not None
    # The invasive "rested about" rewrite is demoted, the typo survives.
    assert [c.replacement for c in response.corrections] == ["The"]
    assert response.degraded_segments == ["seg-0001"]
    assert response.dropped_corrections == 1
    assert response.corrected_text == "The cat sat here quietly."
    assert apply_edits(text, _raw_edits(response)) == response.corrected_text


def test_retry_result_kept_when_strictly_better() -> None:
    text = "Teh cat sat here quietly."
    # First call: invasive rewrite (ratio 0.50 > 0.35). Retry (stricter
    # instruction): minimal fix (ratio 0.10), strictly better, so it wins.
    provider = ScriptedProvider(
        lambda text_, _seg: (
            (
                "The cat rested about quietly.",
                [
                    _edit("Teh", "The"),
                    _edit("sat here", "rested about", CorrectionCategory.GRAMMAR),
                ],
            )
            if provider.calls == 1
            else ("The cat sat here quietly.", [_edit("Teh", "The")])
        )
    )
    response = _run(provider, text, mode=CheckMode.GRAMMAR_ONLY)

    assert provider.calls == 2
    assert response.corrected_text == "The cat sat here quietly."
    assert [c.replacement for c in response.corrections] == ["The"]
    assert response.degraded_segments == []


def test_structural_segment_reaches_provider_never() -> None:
    text = "Hello there.\n```python\nx = 1\n```\nGoodbye now."
    provider = ScriptedProvider(lambda text_, _seg: (text_, []))
    response = _run(provider, text, mode=CheckMode.GRAMMAR_ONLY)

    assert response.corrected_text == text
    assert provider.last_request is not None
    sent = [s.text for s in provider.last_request.segments]
    assert "Hello there." in sent
    assert "Goodbye now." in sent
    assert not any("x = 1" in t for t in sent)
    structural = [s for s in response.segments if "x = 1" in text[s.start : s.end]]
    assert structural and all(s.unchanged for s in structural)


def test_reconcile_derives_second_occurrence_from_diff() -> None:
    text = "teh cat and teh dog."
    corrected = "the cat and the dog."
    # The claim only covers the first occurrence; the backend diff finds both.
    provider = _scripted({text: (corrected, [_edit("teh", "the")])})
    response = _run(provider, text, mode=CheckMode.GRAMMAR_ONLY)

    assert len(response.corrections) == 2
    assert response.corrected_text == corrected
    assert apply_edits(text, _raw_edits(response)) == corrected
    for correction in response.corrections:
        assert correction.original == "teh"
        assert correction.replacement == "the"
        assert correction.category is CorrectionCategory.SPELLING
        assert text[correction.start : correction.end] == "teh"
    assert response.corrections[0].id != response.corrections[1].id


def test_overlapping_claim_cannot_bind_twice() -> None:
    text = "The cat saw the dog and the cow."
    corrected = "The cat met the dog and the cow."
    provider = _scripted(
        {
            text: (
                corrected,
                [
                    _edit("cat saw", "cat met", CorrectionCategory.GRAMMAR),
                    # Its only occurrence overlaps the first claim's span, so
                    # it cannot bind a second time.
                    _edit("saw the dog", "saw the hog", CorrectionCategory.GRAMMAR),
                ],
            )
        }
    )
    response = _run(provider, text, mode=CheckMode.GRAMMAR_ONLY)

    assert response.corrected_text == corrected
    assert len(response.corrections) == 1
    correction = response.corrections[0]
    assert (correction.start, correction.end) == (4, 11)
    assert (correction.original, correction.replacement) == ("cat saw", "cat met")
    assert response.dropped_corrections == 0


def test_unverifiable_claim_is_dropped_not_applied() -> None:
    text = "The cat sat."
    provider = _scripted(
        {
            text: (
                # Corrected text claims a change the edit does not locate.
                ("The cat slept.", [_edit("dog", "slept", CorrectionCategory.GRAMMAR)])
            )
        }
    )
    response = _run(provider, text, mode=CheckMode.GRAMMAR_ONLY)

    # Diff reconciles to what actually changed in the corrected text.
    assert response.corrected_text == "The cat slept."
    assert len(response.corrections) == 1
    correction = response.corrections[0]
    assert (correction.original, correction.replacement) == ("sat", "slept")
    assert text[correction.start : correction.end] == "sat"


def test_segments_report_tiling_and_unchanged_flags() -> None:
    text = "First sentence here. Second sentence follows."
    provider = _scripted(
        {
            "Second sentence follows.": (
                "Second sentence follows now.",
                [_edit("follows", "follows now", CorrectionCategory.GRAMMAR)],
            )
        }
    )
    response = _run(provider, text, mode=CheckMode.BALANCED)

    assert [s.id for s in response.segments] == ["seg-0001", "seg-0002", "seg-0003"]
    first, gap, second = response.segments
    assert text[first.start : first.end] == "First sentence here."
    assert text[gap.start : gap.end] == " "
    assert gap.unchanged is True
    assert first.unchanged is True
    assert second.unchanged is False
    assert text[second.start : second.end] == "Second sentence follows."
