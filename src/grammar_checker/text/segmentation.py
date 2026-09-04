"""Deterministic text segmentation with stable segment IDs.

The backend - never the LLM - splits the user's text into segments that tile
the original string exactly (``"".join(s.text ...) == original``). Fenced
code blocks are never sent to the model: they become structural segments.
Sentence cuts avoid landing inside any protected span, so a URL or inline
code fragment cannot be split across segments.

Stability contract: the same input text always produces the same segment IDs
(``seg-0001`` ... in document order), which is what lets the LLM refer to
segments unambiguously and what makes diffs and feedback reproducible.
"""

import re
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict

from grammar_checker.text.protected_spans import (
    ProtectedSpan,
    ProtectedSpanKind,
    ProtectionResult,
    find_protected_spans,
)

MAX_SEGMENT_CHARS: Final = 800

_TERMINATOR: Final = re.compile(r"[.!?…]+['\"”’)\]]*")
_WORD_BEFORE: Final = re.compile(r"[A-Za-z0-9.]+$")

# Words after which a period does not end a sentence.
_ABBREVIATIONS: Final = frozenset(
    {
        "mr",
        "mrs",
        "ms",
        "dr",
        "prof",
        "sr",
        "jr",
        "st",
        "vs",
        "etc",
        "e.g",
        "i.e",
        "cf",
        "ca",
        "approx",
        "dept",
        "est",
        "inc",
        "ltd",
        "co",
        "corp",
        "no",
        "vol",
        "ed",
        "pp",
        "fig",
        "al",
        "seq",
        "viz",
    }
)


class SegmentKind(StrEnum):
    CHECKABLE = "checkable"
    STRUCTURAL = "structural"


class Segment(BaseModel):
    """A tiling piece of the original text with a stable ID."""

    model_config = ConfigDict(frozen=True)

    id: str
    text: str
    start: int
    end: int
    kind: SegmentKind

    @property
    def checkable(self) -> bool:
        return self.kind == SegmentKind.CHECKABLE


class SegmentationResult(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    original_text: str
    segments: tuple[Segment, ...]
    protection: ProtectionResult

    @property
    def checkable(self) -> tuple[Segment, ...]:
        return tuple(s for s in self.segments if s.checkable)

    def verify_tiling(self) -> bool:
        """Reconstructing from segments must reproduce the original text."""
        return "".join(s.text for s in self.segments) == self.original_text

    def get(self, segment_id: str) -> Segment | None:
        for segment in self.segments:
            if segment.id == segment_id:
                return segment
        return None


def build_segments(
    text: str, protected_terms: tuple[str, ...] | list[str] = ()
) -> SegmentationResult:
    """Segment ``text`` into tiling segments plus the protection map."""
    protection = find_protected_spans(text, protected_terms)
    fences = [s for s in protection.spans if s.kind == ProtectedSpanKind.CODE_FENCE]
    other_spans = [s for s in protection.spans if s.kind != ProtectedSpanKind.CODE_FENCE]

    segments: list[Segment] = []
    pos = 0
    length = len(text)
    while pos < length:
        fence = next((f for f in fences if f.start <= pos < f.end), None)
        if fence is not None:
            _emit(segments, text, pos, fence.end, SegmentKind.STRUCTURAL)
            pos = fence.end
            continue
        ws_end = pos
        while ws_end < length and text[ws_end].isspace():
            ws_end += 1
        if ws_end > pos:
            _emit(segments, text, pos, ws_end, SegmentKind.STRUCTURAL)
            pos = ws_end
            continue
        next_fence = min((f.start for f in fences if f.start > pos), default=length)
        limit = min(next_fence, length)
        cut = _find_sentence_end(text, pos, limit, other_spans)
        run = cut - pos if cut is not None else limit - pos
        if run > MAX_SEGMENT_CHARS:
            split = _split_long(text, pos, pos + MAX_SEGMENT_CHARS, other_spans)
            cut = split if split is not None else pos + MAX_SEGMENT_CHARS
        elif cut is None:
            cut = limit
        _emit(segments, text, pos, cut, SegmentKind.CHECKABLE)
        pos = cut
    return SegmentationResult(original_text=text, segments=tuple(segments), protection=protection)


def _emit(segments: list[Segment], text: str, start: int, end: int, kind: SegmentKind) -> None:
    segments.append(
        Segment(
            id=f"seg-{len(segments) + 1:04d}",
            text=text[start:end],
            start=start,
            end=end,
            kind=kind,
        )
    )


def _find_sentence_end(text: str, pos: int, limit: int, spans: list[ProtectedSpan]) -> int | None:
    """Find the earliest valid sentence cut in ``[pos, limit)``.

    A cut is valid when the terminator is followed by whitespace or end of
    region, the preceding word is not a known abbreviation or a single
    initial, and the cut position is not inside a protected span.
    """
    for match in _TERMINATOR.finditer(text, pos, limit):
        end = match.end()
        following = text[end] if end < len(text) else " "
        if not following.isspace():
            continue
        word_match = _WORD_BEFORE.search(text, pos, match.start())
        if word_match and word_match.group(0).lower() in _ABBREVIATIONS:
            continue
        if _is_single_initial(text, match.start()):
            continue
        if any(s.start < end < s.end for s in spans):
            continue
        return end
    return None


def _is_single_initial(text: str, terminator_start: int) -> bool:
    """``J. Smith`` - a lone uppercase initial should not end a sentence."""
    if text[terminator_start - 1 : terminator_start] != ".":
        return False
    if terminator_start < 2 or not text[terminator_start - 2].isupper():
        return False
    return terminator_start < 3 or text[terminator_start - 3].isspace()


def _split_long(text: str, lo: int, hi: int, spans: list[ProtectedSpan]) -> int | None:
    """Split an over-long run at the last whitespace outside protected spans."""
    candidate = min(hi, len(text)) - 1
    while candidate > lo:
        if text[candidate].isspace() and not any(s.start < candidate < s.end for s in spans):
            return candidate + 1
        candidate -= 1
    return None
