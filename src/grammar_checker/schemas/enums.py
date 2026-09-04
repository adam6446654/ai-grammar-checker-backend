"""Shared domain enums used by request schemas, providers, and responses."""

from enum import StrEnum


class CheckMode(StrEnum):
    """Correction aggressiveness selected by the caller.

    ``grammar_only`` keeps VoiceLock at its strictest and accepts only
    objective error classes. ``polish`` is the one mode where subjective
    rewriting (including dropping voice traits like profanity) is allowed.
    """

    GRAMMAR_ONLY = "grammar_only"
    BALANCED = "balanced"
    POLISH = "polish"
    LEARNING = "learning"


class WritingIntent(StrEnum):
    """Writing intent profile that biases prompt guidance."""

    CASUAL = "casual"
    BUSINESS = "business"
    ACADEMIC = "academic"
    CREATIVE = "creative"
    TECHNICAL = "technical"
    SOCIAL = "social"
    GENERAL = "general"


class CorrectionCategory(StrEnum):
    """Class of a correction.

    ``grammar``, ``spelling``, and ``punctuation`` can be objective errors;
    the rest are subjective and are returned as optional suggestions.
    """

    GRAMMAR = "grammar"
    SPELLING = "spelling"
    PUNCTUATION = "punctuation"
    WORD_CHOICE = "word_choice"
    CLARITY = "clarity"
    STYLE = "style"
    TONE = "tone"
    CONSISTENCY = "consistency"


class ReviewLevel(StrEnum):
    """Deterministic review label for a correction.

    ``safe`` means the edit is an objective correction that survived every
    guard. ``review`` means a guard flagged it (or it is an objective change
    with ambiguity). ``optional`` means subjective suggestion. No
    probabilistic "confidence" is exposed anywhere.
    """

    SAFE = "safe"
    REVIEW = "review"
    OPTIONAL = "optional"


OBJECTIVE_CATEGORIES: frozenset[CorrectionCategory] = frozenset(
    {
        CorrectionCategory.GRAMMAR,
        CorrectionCategory.SPELLING,
        CorrectionCategory.PUNCTUATION,
    }
)
