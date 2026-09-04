"""Grammar orchestration pipeline.

Flow per request:

1. Segment the text locally (stable IDs, tiling, protected spans detected).
2. Call the provider router (OpenAI primary, Gemini backup).
3. Validate every claimed edit against the real segment text, dropping
   anything that does not correspond to it, overlaps a protected span, or
   belongs to a category the mode does not allow.
4. Reconcile claims against the provider's corrected text via a local
   diff whenever they disagree - the backend, not the model, decides
   what changed and where.
5. Run Meaning Guard and VoiceLock per edit; compute review levels
   deterministically (no fake confidence scores).
6. Enforce the per-segment VoiceLock rewrite ratio: at most one stricter
   retry; if still invasive, keep a minimal objective subset and report
   the degraded segments.

The response's corrected text is always reconstructed from the backend's
own validated edits - provider output text is never applied blindly.
Text is never persisted or logged by this module.
"""

import logging
from dataclasses import dataclass, field, replace
from typing import Final

from grammar_checker.correction_ids import correction_id, full_text_fingerprint
from grammar_checker.correction_index import CorrectionIndex
from grammar_checker.guard.meaning_guard import evaluate_edit, summarize_reasons
from grammar_checker.guard.voicelock import (
    evaluate_edit_voicelock,
    segment_change_ratio_ratio_threshold,
)
from grammar_checker.languages import resolve_dialect, resolve_language
from grammar_checker.logging_setup import log_event
from grammar_checker.obs import metrics
from grammar_checker.providers.base import (
    ProviderCheckRequest,
    ProviderCheckResult,
    ProviderEdit,
    ProviderSegmentFinding,
    ProviderSegmentRequest,
)
from grammar_checker.providers.router import ProviderRouter
from grammar_checker.schemas.enums import (
    OBJECTIVE_CATEGORIES,
    CheckMode,
    CorrectionCategory,
    ReviewLevel,
)
from grammar_checker.schemas.requests import CheckRequest
from grammar_checker.schemas.responses import (
    CheckResponse,
    CorrectionOut,
    SegmentOut,
)
from grammar_checker.text.diff import RawEdit, apply_edits, change_ratio, diff_segment
from grammar_checker.text.protected_spans import spans_in_range
from grammar_checker.text.segmentation import (
    Segment,
    SegmentationResult,
    SegmentKind,
    build_segments,
)

logger = logging.getLogger(__name__)

_RETRY_INSTRUCTION = (
    "A previous attempt rewrote the text far too aggressively. Return ONLY "
    "small, minimal, objective corrections (grammar, spelling, punctuation). "
    "Keep every other character - contractions, slang, phrasing, capitalization, "
    "formatting - exactly as provided. When in doubt, return the segment "
    "unchanged."
)
_LONG_OBJECTIVE_SPAN = 120
# Short sentences: any real fix is a large fraction of the text, so the
# VoiceLock ratio is computed against a minimum effective length. Without
# this, brief segments would have every legitimate correction demoted.
# Calibrated against evals/: 30 chars covers a typical short clause, so a
# one-word spelling fix ("definately") survives grammar_only while whole-
# sentence rewrites still blow the budget.
_MIN_EFFECTIVE_CHARS: Final = 30
_EXPLANATION_FALLBACKS: dict[CorrectionCategory, str] = {
    CorrectionCategory.GRAMMAR: "Grammar error corrected.",
    CorrectionCategory.SPELLING: "Spelling corrected.",
    CorrectionCategory.PUNCTUATION: "Punctuation corrected.",
    CorrectionCategory.WORD_CHOICE: "Word choice suggestion.",
    CorrectionCategory.CLARITY: "Clarity suggestion.",
    CorrectionCategory.STYLE: "Style suggestion.",
    CorrectionCategory.TONE: "Tone suggestion.",
    CorrectionCategory.CONSISTENCY: "Consistency suggestion.",
}


@dataclass
class _WorkingEdit:
    """A position-verified edit, offsets relative to its segment."""

    start: int
    end: int
    original: str
    replacement: str
    category: CorrectionCategory
    explanation: str
    rule_id: str
    meaning_reasons: tuple[str, ...] = ()
    voice_reasons: tuple[str, ...] = ()
    level: ReviewLevel = ReviewLevel.SAFE

    @property
    def objective(self) -> bool:
        return self.category in OBJECTIVE_CATEGORIES


@dataclass
class _SegmentOutcome:
    segment: Segment
    edits: list[_WorkingEdit] = field(default_factory=list)
    dropped: int = 0
    degraded: bool = False


class Orchestrator:
    def __init__(
        self,
        router: ProviderRouter,
        correction_secret: bytes,
        index: CorrectionIndex,
    ) -> None:
        self._router = router
        self._secret = correction_secret
        self._index = index

    async def run(self, request: CheckRequest, request_id: str) -> CheckResponse:
        text = request.text
        segmentation = build_segments(text, request.protected_terms)
        language = resolve_language(request.language)
        dialect = resolve_dialect(request.language, request.dialect, text)

        provider_request = _build_provider_request(
            request, segmentation.checkable, language.name, language.guidance, dialect
        )
        outcome = await self._router.check(provider_request)
        outcomes = _process_segments(outcome.result, segmentation, request.mode)

        # VoiceLock ratio enforcement with at most one stricter retry.
        if _needs_retry(outcomes, request.mode):
            retry_request = replace(provider_request, extra_instruction=_RETRY_INSTRUCTION)
            retry_outcome = await self._router.check(retry_request)
            retried = _process_segments(retry_outcome.result, segmentation, request.mode)
            if _better(retried, outcomes):
                outcome, outcomes = retry_outcome, retried
            log_event(logger, "grammar.voicelock.retry", request_id=request_id)

        corrections, dropped, degraded = self._finalize(
            outcomes, segmentation, request.mode, outcome.provider, outcome.model, dialect
        )
        corrected_text = apply_edits(
            text,
            [RawEdit(c.start, c.end, c.original, c.replacement) for c in corrections],
        )
        for c in corrections:
            metrics.CORRECTIONS_TOTAL.labels(category=c.category.value, level=c.level.value).inc()

        response = CheckResponse(
            request_id=request_id,
            provider=outcome.provider,
            model=outcome.model,
            mode=request.mode,
            dialect=dialect,
            intent=request.intent,
            change_ratio=round(
                change_ratio(
                    len(text),
                    [RawEdit(c.start, c.end, c.original, c.replacement) for c in corrections],
                ),
                4,
            ),
            corrected_text=corrected_text,
            corrections=corrections,
            segments=[
                SegmentOut(
                    id=s.id,
                    start=s.start,
                    end=s.end,
                    unchanged=s.kind is SegmentKind.STRUCTURAL
                    or not any(c.segment_id == s.id for c in corrections),
                )
                for s in segmentation.segments
            ],
            degraded_segments=degraded,
            dropped_corrections=dropped,
        )
        log_event(
            logger,
            "grammar.check.completed",
            request_id=request_id,
            char_count=len(text),
            word_count=len(text.split()),
            segment_count=len(segmentation.segments),
            correction_count=len(corrections),
            dropped_corrections=dropped,
            degraded_segment_count=len(degraded),
            change_ratio=response.change_ratio,
            provider=outcome.provider,
            model=outcome.model,
        )
        return response

    def _finalize(
        self,
        outcomes: list[_SegmentOutcome],
        segmentation: SegmentationResult,
        mode: CheckMode,
        provider: str,
        model: str,
        dialect: str,
    ) -> tuple[list[CorrectionOut], int, list[str]]:
        """Apply segment-level ratio demotion and build final corrections."""
        fingerprint = full_text_fingerprint(segmentation.original_text)
        threshold = segment_change_ratio_ratio_threshold(mode)
        corrections: list[CorrectionOut] = []
        dropped = sum(o.dropped for o in outcomes)
        degraded: list[str] = []

        for outcome in outcomes:
            segment = outcome.segment
            if _segment_ratio(outcome) > threshold:
                before = len(outcome.edits)
                outcome.edits = _demote(
                    outcome.edits,
                    threshold,
                    max(len(segment.text), _MIN_EFFECTIVE_CHARS),
                )
                dropped += before - len(outcome.edits)
                outcome.degraded = True
                degraded.append(segment.id)

            for occurrence, edit in enumerate(sorted(outcome.edits, key=lambda e: e.start)):
                corrections.append(
                    CorrectionOut(
                        id=correction_id(
                            self._secret,
                            fingerprint,
                            segment.id,
                            occurrence,
                            edit.original,
                            edit.replacement,
                        ),
                        segment_id=segment.id,
                        start=segment.start + edit.start,
                        end=segment.start + edit.end,
                        original=edit.original,
                        replacement=edit.replacement,
                        category=edit.category,
                        level=edit.level,
                        explanation=edit.explanation,
                        rule_id=edit.rule_id,
                        meaning_guard=bool(edit.meaning_reasons),
                        voicelock=bool(edit.voice_reasons),
                    )
                )
                self._index.register(
                    corrections[-1].id,
                    provider=provider,
                    model=model,
                    mode=mode,
                    dialect=dialect,
                    category=edit.category,
                )
        corrections.sort(key=lambda c: (c.start, c.end))
        return corrections, dropped, degraded


def _build_provider_request(
    request: CheckRequest,
    checkable: tuple[Segment, ...],
    language_name: str,
    language_guidance: str,
    dialect: str,
) -> ProviderCheckRequest:
    return ProviderCheckRequest(
        segments=tuple(ProviderSegmentRequest(segment_id=s.id, text=s.text) for s in checkable),
        mode=request.mode,
        language_name=language_name,
        language_guidance=language_guidance,
        dialect=dialect,
        intent=request.intent,
        target_tone=request.target_tone,
        protected_terms=tuple(request.protected_terms),
        style_rules=tuple(request.custom_style_rules),
    )


def _process_segments(
    result: ProviderCheckResult,
    segmentation: SegmentationResult,
    mode: CheckMode,
) -> list[_SegmentOutcome]:
    """Validate claims, reconcile with the corrected text, run the guards."""
    findings = {f.segment_id: f for f in result.findings}
    outcomes: list[_SegmentOutcome] = []
    for segment in segmentation.checkable:
        finding = findings.get(segment.id)
        spans = spans_in_range(segmentation.protection.spans, segment.start, segment.end)
        rel_spans = [(s.start - segment.start, s.end - segment.start) for s in spans]
        edits, dropped = _claim_edits(finding, segment, rel_spans, mode)
        edits = _reconcile(finding, segment, rel_spans, edits)
        edits = _resolve_overlaps(edits)
        edits, guard_dropped = _apply_guards(edits, mode)
        outcomes.append(
            _SegmentOutcome(segment=segment, edits=edits, dropped=dropped + guard_dropped)
        )
    return outcomes


def _claim_edits(
    finding: ProviderSegmentFinding | None,
    segment: Segment,
    rel_spans: list[tuple[int, int]],
    mode: CheckMode,
) -> tuple[list[_WorkingEdit], int]:
    """Turn provider edit claims into position-verified working edits.

    A claim survives only when its ``original`` text actually occurs in the
    segment (occurrences are consumed left to right so repeated substrings
    cannot collide) and it does not touch a protected span. Everything else
    is a hallucination or over-reach and is dropped.
    """
    if finding is None:
        return [], 0
    edits: list[_WorkingEdit] = []
    dropped = 0
    consumed: list[tuple[int, int]] = []
    for claim in finding.edits:
        if mode is CheckMode.GRAMMAR_ONLY and claim.category not in OBJECTIVE_CATEGORIES:
            continue
        position = _find_occurrence(segment.text, claim.original, consumed)
        if position is None:
            continue
        span = (position, position + len(claim.original))
        consumed.append(span)
        if _overlaps_protected(span, rel_spans):
            dropped += 1
            continue
        edits.append(
            _WorkingEdit(
                start=position,
                end=span[1],
                original=claim.original,
                replacement=claim.replacement,
                category=claim.category,
                explanation=claim.explanation,
                rule_id=claim.rule_id,
            )
        )
    return edits, dropped


def _reconcile(
    finding: ProviderSegmentFinding | None,
    segment: Segment,
    rel_spans: list[tuple[int, int]],
    claimed: list[_WorkingEdit],
) -> list[_WorkingEdit]:
    """Guarantee the edits reproduce the provider's corrected text.

    When the claimed edits do not reconstruct the provider's corrected text,
    the backend diff is authoritative: claims are replaced by diff-derived
    edits, with claim annotations matched back by replacement text so
    categories and explanations survive wherever possible.
    """
    if finding is None:
        return claimed
    try:
        candidate = apply_edits(
            segment.text,
            [RawEdit(e.start, e.end, e.original, e.replacement) for e in claimed],
        )
    except ValueError:
        candidate = None
    if candidate == finding.corrected_text:
        return claimed
    diffed = diff_segment(segment.text, finding.corrected_text, rel_spans)
    annotations: dict[str, ProviderEdit] = {}
    for claim in finding.edits:
        annotations.setdefault(claim.replacement, claim)
    merged: list[_WorkingEdit] = []
    for raw in diffed:
        if _overlaps_protected((raw.start, raw.end), rel_spans):
            continue
        annotation = annotations.get(raw.replacement)
        merged.append(
            _WorkingEdit(
                start=raw.start,
                end=raw.end,
                original=raw.original,
                replacement=raw.replacement,
                category=(
                    annotation.category if annotation is not None else CorrectionCategory.GRAMMAR
                ),
                explanation=annotation.explanation if annotation is not None else "",
                rule_id=annotation.rule_id if annotation is not None else "",
            )
        )
    return merged if merged else claimed


def _apply_guards(edits: list[_WorkingEdit], mode: CheckMode) -> tuple[list[_WorkingEdit], int]:
    """Meaning Guard + VoiceLock verdicts and deterministic review levels."""
    kept: list[_WorkingEdit] = []
    dropped = 0
    for edit in edits:
        meaning = evaluate_edit(edit.original, edit.replacement, segment_start=edit.start)
        voice = evaluate_edit_voicelock(edit.original, edit.replacement, mode)
        if voice.drop:
            dropped += 1
            continue
        edit.meaning_reasons = meaning.reasons
        edit.voice_reasons = voice.reasons
        if edit.category not in OBJECTIVE_CATEGORIES:
            edit.level = ReviewLevel.OPTIONAL
        elif meaning.violated or voice.violated or len(edit.original) > _LONG_OBJECTIVE_SPAN:
            edit.level = ReviewLevel.REVIEW
        else:
            edit.level = ReviewLevel.SAFE
        if not edit.explanation:
            reasons = summarize_reasons([*meaning.reasons, *voice.reasons])
            edit.explanation = (
                reasons
                if reasons and edit.level is ReviewLevel.REVIEW
                else _EXPLANATION_FALLBACKS[edit.category]
            )
        kept.append(edit)
    return kept, dropped


def _resolve_overlaps(edits: list[_WorkingEdit]) -> list[_WorkingEdit]:
    """Keep the earliest edit at any position; overlapping later ones lose."""
    kept: list[_WorkingEdit] = []
    for edit in sorted(edits, key=lambda e: (e.start, e.end)):
        if kept and edit.start < kept[-1].end:
            continue
        kept.append(edit)
    return kept


def _segment_ratio(outcome: _SegmentOutcome) -> float:
    return change_ratio(
        max(len(outcome.segment.text), _MIN_EFFECTIVE_CHARS),
        [RawEdit(e.start, e.end, e.original, e.replacement) for e in outcome.edits],
    )


def _demote(edits: list[_WorkingEdit], threshold: float, segment_len: int) -> list[_WorkingEdit]:
    """Greedily keep objective, smallest edits first under the threshold."""
    keep: list[_WorkingEdit] = []
    used = 0.0
    budget = threshold * max(segment_len, 1)
    for edit in sorted(
        edits, key=lambda e: (not e.objective, len(e.original) + len(e.replacement))
    ):
        cost = max(len(edit.original), len(edit.replacement))
        if used + cost > budget:
            continue
        keep.append(edit)
        used += cost
    return keep


def _needs_retry(outcomes: list[_SegmentOutcome], mode: CheckMode) -> bool:
    """True when any segment exceeds the mode's VoiceLock rewrite ratio."""
    threshold = segment_change_ratio_ratio_threshold(mode)
    return any(_segment_ratio(o) > threshold for o in outcomes)


def _better(cand: list[_SegmentOutcome], base: list[_SegmentOutcome]) -> bool:
    def worst(outcomes: list[_SegmentOutcome]) -> float:
        return max((_segment_ratio(o) for o in outcomes), default=0.0)

    return worst(cand) < worst(base)


def _find_occurrence(text: str, needle: str, consumed: list[tuple[int, int]]) -> int | None:
    """Locate the first unconsumed occurrence of ``needle`` in ``text``."""
    if not needle:
        return None
    start = 0
    while True:
        index = text.find(needle, start)
        if index < 0:
            return None
        span = (index, index + len(needle))
        if not any(index < c_end and span[1] > c_start for c_start, c_end in consumed):
            return index
        start = index + 1


def _overlaps_protected(span: tuple[int, int], rel_spans: list[tuple[int, int]]) -> bool:
    """True when ``span`` covers any character of a protected range."""
    return any(span[0] < p_end and span[1] > p_start for p_start, p_end in rel_spans)
