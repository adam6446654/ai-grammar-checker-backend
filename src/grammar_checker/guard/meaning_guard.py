"""Meaning Guard.

A correction that touches meaning-sensitive content - numbers, dates,
prices, percentages, negation, modality, comparisons, quoted values,
citations, identifiers, detectable proper nouns - must never be labelled
``safe``. This module computes that verdict deterministically from the edit
strings themselves; no LLM output is trusted for the decision.
"""

import re
from collections.abc import Iterable
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict


class MeaningTokenKind(StrEnum):
    NUMBER = "number"
    CURRENCY = "currency"
    PERCENT = "percent"
    DATE = "date"
    IDENTIFIER = "identifier"
    NEGATION = "negation"
    MODAL = "modal"
    COMPARISON = "comparison"
    QUOTED_VALUE = "quoted_value"
    CITATION = "citation"
    PROPER_NOUN = "proper_noun"


class MeaningToken(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: MeaningTokenKind
    value: str
    start: int


class MeaningGuardVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    violated: bool
    reasons: tuple[str, ...] = ()


_NUMBER: Final = re.compile(r"\d+(?:[.,]\d+)*")
_CURRENCY: Final = re.compile(
    r"[$€£¥₹]\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|INR|CAD|AUD)\b"
)
_PERCENT: Final = re.compile(r"\d+(?:\.\d+)?\s?%")
_DATE: Final = re.compile(
    r"\b\d{4}-\d{2}-\d{2}\b"
    r"|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"
    r"|\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?"
    r"|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+\d{1,2}(?:,?\s*\d{4})?\b"
    r"|\b(?:19|20)\d{2}\b"
)
_IDENTIFIER: Final = re.compile(
    r"\b[a-z]+(?:[A-Z][a-zA-Z0-9]*)+\b|\b[a-z]+(?:_[a-z0-9]+)+\b|\b[A-Z]{2,}\d*\b"
)
_NEGATION: Final = re.compile(
    r"\b(?:not|no|never|none|nobody|nothing|nowhere|neither|nor|cannot|without"
    r"|hardly|barely)\b|\b\w+n't\b",
    re.IGNORECASE,
)
_MODAL: Final = re.compile(r"\b(?:can|could|may|might|must|shall|should|will|would|ought)\b")
_COMPARISON: Final = re.compile(
    r"\b(?:more|less|fewer|than|better|worse|best|worst|most|least)\b",
    re.IGNORECASE,
)
_QUOTED: Final = re.compile(r"\"[^\"]{1,160}\"|'[^']{1,160}'|“[^”]{1,160}”|‘[^’]{1,160}’")
_CITATION: Final = re.compile(r"\([^()]{0,120}\b(?:19|20)\d{2}\b[^()]{0,120}\)|\bet al\.?|\[\d+\]")
_PROPER_NOUN: Final = re.compile(r"\b[A-Z][a-z]{2,}\b")

_PATTERNS: Final[tuple[tuple[MeaningTokenKind, re.Pattern[str]], ...]] = (
    (MeaningTokenKind.CURRENCY, _CURRENCY),
    (MeaningTokenKind.PERCENT, _PERCENT),
    (MeaningTokenKind.DATE, _DATE),
    (MeaningTokenKind.CITATION, _CITATION),
    (MeaningTokenKind.QUOTED_VALUE, _QUOTED),
    (MeaningTokenKind.IDENTIFIER, _IDENTIFIER),
    (MeaningTokenKind.NUMBER, _NUMBER),
    (MeaningTokenKind.NEGATION, _NEGATION),
    (MeaningTokenKind.MODAL, _MODAL),
    (MeaningTokenKind.COMPARISON, _COMPARISON),
)

# Kinds whose value must survive verbatim into the replacement.
_MUST_PRESERVE: Final = frozenset(MeaningTokenKind)
# Kinds counted as "introduced" when they appear only in the replacement.
# Negation is included deliberately: a correction that adds "not" flips the
# claim and must surface for review, never pass silently.
_INTRODUCTION_KINDS: Final = frozenset(
    {
        MeaningTokenKind.NUMBER,
        MeaningTokenKind.CURRENCY,
        MeaningTokenKind.PERCENT,
        MeaningTokenKind.QUOTED_VALUE,
        MeaningTokenKind.NEGATION,
    }
)


def find_meaning_tokens(text: str, *, segment_start: int = 0) -> list[MeaningToken]:
    """Detect meaning-sensitive tokens in ``text``.

    ``segment_start`` is the offset of ``text`` within its containing
    segment; a mid-segment capitalized word is treated as a detectable
    proper noun, while a capitalized word at the very start of the segment
    is not (that is ordinary sentence capitalization).
    """
    tokens: list[MeaningToken] = []
    seen_spans: set[tuple[int, int]] = set()
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            span = (match.start(), match.end())
            if span in seen_spans:
                continue
            seen_spans.add(span)
            tokens.append(MeaningToken(kind=kind, value=match.group(0), start=match.start()))
    for match in _PROPER_NOUN.finditer(text):
        span = (match.start(), match.end())
        if span in seen_spans:
            continue
        absolute = segment_start + match.start()
        if absolute == 0:
            continue
        if match.start() > 0 and text[match.start() - 1] in ".!?\n":
            continue
        seen_spans.add(span)
        tokens.append(
            MeaningToken(
                kind=MeaningTokenKind.PROPER_NOUN,
                value=match.group(0),
                start=match.start(),
            )
        )
    return sorted(tokens, key=lambda t: t.start)


def evaluate_edit(
    original: str, replacement: str, *, segment_start: int = 0
) -> MeaningGuardVerdict:
    """Decide whether an edit touches meaning-sensitive content.

    Returns a verdict with stable machine-readable reasons such as
    ``dropped_negation:never`` or ``introduced_number:42``; a violated edit
    must be reviewed, never silently passed as ``safe``.
    """
    reasons: list[str] = []
    for token in find_meaning_tokens(original, segment_start=segment_start):
        if token.kind is MeaningTokenKind.PROPER_NOUN:
            preserved = _proper_noun_preserved(token.value, replacement)
        else:
            preserved = token.value in replacement
        if not preserved:
            reasons.append(f"dropped_{token.kind.value}:{token.value}")
    for token in find_meaning_tokens(replacement, segment_start=segment_start):
        if token.kind in _INTRODUCTION_KINDS and token.value not in original:
            reasons.append(f"introduced_{token.kind.value}:{token.value}")
    return MeaningGuardVerdict(violated=bool(reasons), reasons=tuple(reasons))


def _proper_noun_preserved(value: str, replacement: str) -> bool:
    """A proper noun survives if the exact form is still present."""
    return value in replacement


def summarize_reasons(reasons: Iterable[str], limit: int = 3) -> str:
    """Compact human-readable summary used in correction explanations."""
    all_reasons = list(reasons)
    picked = all_reasons[:limit]
    more = len(all_reasons) - len(picked)
    summary = ", ".join(picked)
    if more > 0:
        summary += f" (+{more} more)"
    return summary
