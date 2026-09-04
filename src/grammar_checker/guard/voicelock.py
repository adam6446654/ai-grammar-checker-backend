"""VoiceLock.

VoiceLock biases corrections toward the smallest possible edit and protects
author-specific traits: contractions, slang, casual markers, profanity,
emoji, intentional capitalization, and rhythm devices. A trait detected in
the original span must survive into the replacement; otherwise the policy
table below either drops the edit (it was over-reach, not an error) or
demotes it to ``review``. ``polish`` mode is the explicit opt-out.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from grammar_checker.schemas.enums import CheckMode


class VoiceTraitKind(StrEnum):
    CONTRACTION = "contraction"
    PROFANITY = "profanity"
    SLANG = "slang"
    CASUAL_MARKER = "casual_marker"
    EMOJI = "emoji"
    ALL_CAPS = "all_caps"
    REPEATED_PUNCT = "repeated_punct"
    ELLIPSIS = "ellipsis"


class VoiceTraitHit(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: VoiceTraitKind
    value: str
    start: int
    end: int


class VoiceLockVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    violated: bool
    reasons: tuple[str, ...] = ()
    # Traits whose loss forces the edit to be dropped outright (policy).
    drop: bool = False


_CONTRACTION: re.Pattern[str] = re.compile(r"\b\w+(?:n't|'ll|'re|'ve|'d|'m)\b")
_EMOJI: re.Pattern[str] = re.compile(
    r"(?:[\U0001F000-\U0001FAFF☀-➿⬀-⯿]️?"
    r"(?:‍[\U0001F000-\U0001FAFF☀-➿])*)"
    r"|(?:[:;=8xX][\-o^']?(?:\)|\(|D|P|p|O|o|3|/|\\\|))"
)
_ALL_CAPS: re.Pattern[str] = re.compile(r"\b[A-Z]{2,}\b")
_REPEATED_PUNCT: re.Pattern[str] = re.compile(r"[!?]{2,}")
_ELLIPSIS: re.Pattern[str] = re.compile(r"\.{3,}|…")

PROFANITY: frozenset[str] = frozenset(
    {
        "fuck",
        "fucking",
        "shit",
        "shitty",
        "bastard",
        "bitch",
        "asshole",
        "dick",
        "damn",
        "goddamn",
        "crap",
        "piss",
        "cunt",
        "dumbass",
        "bollocks",
    }
)
SLANG: frozenset[str] = frozenset(
    {
        "gonna",
        "wanna",
        "gotta",
        "kinda",
        "sorta",
        "lemme",
        "gimme",
        "dunno",
        "cuz",
        "ain't",
        "y'all",
        "outta",
        "lotta",
        "sup",
        "ya",
    }
)
CASUAL_MARKERS: frozenset[str] = frozenset(
    {
        "ok",
        "okay",
        "hmm",
        "hmmm",
        "uh",
        "um",
        "uhh",
        "umm",
        "yeah",
        "yep",
        "nope",
        "nah",
        "lol",
        "lmao",
        "rofl",
        "btw",
        "omg",
        "wow",
        "haha",
        "hehe",
        "idk",
        "tbh",
        "ngl",
    }
)

_WORD: re.Pattern[str] = re.compile(r"\b[\w']+\b")


def find_voice_traits(text: str) -> list[VoiceTraitHit]:
    """Detect author-voice traits in ``text`` (position-annotated)."""
    hits: list[VoiceTraitHit] = []
    for match in _CONTRACTION.finditer(text):
        hits.append(
            VoiceTraitHit(
                kind=VoiceTraitKind.CONTRACTION,
                value=match.group(0),
                start=match.start(),
                end=match.end(),
            )
        )
    for word in _WORD.finditer(text):
        lowered = word.group(0).lower()
        if lowered in PROFANITY:
            hits.append(
                VoiceTraitHit(
                    kind=VoiceTraitKind.PROFANITY,
                    value=word.group(0),
                    start=word.start(),
                    end=word.end(),
                )
            )
        elif lowered in SLANG:
            hits.append(
                VoiceTraitHit(
                    kind=VoiceTraitKind.SLANG,
                    value=word.group(0),
                    start=word.start(),
                    end=word.end(),
                )
            )
        elif lowered in CASUAL_MARKERS:
            hits.append(
                VoiceTraitHit(
                    kind=VoiceTraitKind.CASUAL_MARKER,
                    value=word.group(0),
                    start=word.start(),
                    end=word.end(),
                )
            )
    for match in _EMOJI.finditer(text):
        if match.group(0):
            hits.append(
                VoiceTraitHit(
                    kind=VoiceTraitKind.EMOJI,
                    value=match.group(0),
                    start=match.start(),
                    end=match.end(),
                )
            )
    for match in _ALL_CAPS.finditer(text):
        hits.append(
            VoiceTraitHit(
                kind=VoiceTraitKind.ALL_CAPS,
                value=match.group(0),
                start=match.start(),
                end=match.end(),
            )
        )
    for match in _REPEATED_PUNCT.finditer(text):
        hits.append(
            VoiceTraitHit(
                kind=VoiceTraitKind.REPEATED_PUNCT,
                value=match.group(0),
                start=match.start(),
                end=match.end(),
            )
        )
    for match in _ELLIPSIS.finditer(text):
        hits.append(
            VoiceTraitHit(
                kind=VoiceTraitKind.ELLIPSIS,
                value=match.group(0),
                start=match.start(),
                end=match.end(),
            )
        )
    return sorted(hits, key=lambda h: h.start)


@dataclass(frozen=True)
class _TraitPolicy:
    """What happens per mode when a trait present in the original vanishes."""

    dropped_modes: frozenset[CheckMode]
    flagged_modes: frozenset[CheckMode]
    case_sensitive: bool


_NONE = frozenset[CheckMode]()
_ALL_GUARDED = frozenset({CheckMode.GRAMMAR_ONLY, CheckMode.BALANCED, CheckMode.LEARNING})

_POLICY: dict[VoiceTraitKind, _TraitPolicy] = {
    VoiceTraitKind.PROFANITY: _TraitPolicy(_ALL_GUARDED, _NONE, case_sensitive=False),
    VoiceTraitKind.CONTRACTION: _TraitPolicy(
        frozenset({CheckMode.GRAMMAR_ONLY}),
        frozenset({CheckMode.BALANCED, CheckMode.LEARNING}),
        case_sensitive=False,
    ),
    VoiceTraitKind.SLANG: _TraitPolicy(
        frozenset({CheckMode.GRAMMAR_ONLY}),
        frozenset({CheckMode.BALANCED, CheckMode.LEARNING}),
        case_sensitive=False,
    ),
    VoiceTraitKind.CASUAL_MARKER: _TraitPolicy(
        frozenset({CheckMode.GRAMMAR_ONLY}),
        frozenset({CheckMode.BALANCED, CheckMode.LEARNING}),
        case_sensitive=False,
    ),
    VoiceTraitKind.EMOJI: _TraitPolicy(_NONE, _ALL_GUARDED, case_sensitive=True),
    VoiceTraitKind.ALL_CAPS: _TraitPolicy(_NONE, _ALL_GUARDED, case_sensitive=True),
    VoiceTraitKind.REPEATED_PUNCT: _TraitPolicy(_NONE, _ALL_GUARDED, case_sensitive=True),
    VoiceTraitKind.ELLIPSIS: _TraitPolicy(_NONE, _ALL_GUARDED, case_sensitive=True),
}


def evaluate_edit_voicelock(original: str, replacement: str, mode: CheckMode) -> VoiceLockVerdict:
    """Decide whether an edit destroys author voice traits.

    ``polish`` mode skips the check entirely: the user explicitly asked for
    rewriting. Otherwise a vanished trait either drops the edit or demotes
    it to ``review`` per the policy table.
    """
    if mode is CheckMode.POLISH:
        return VoiceLockVerdict(violated=False)
    reasons: list[str] = []
    drop = False
    for hit in _span_traits(original):
        policy = _POLICY[hit.kind]
        if policy.case_sensitive:
            survived = hit.value in replacement
        else:
            survived = hit.value.lower() in replacement.lower()
        if (
            not survived
            and hit.kind is VoiceTraitKind.CONTRACTION
            and _CONTRACTION.search(replacement)
        ):
            # The exact token may change when grammar demands it ("he don't"
            # -> "he doesn't") while the contracted style itself survives.
            # Only an actual expansion ("don't" -> "do not") loses voice.
            survived = True
        if survived:
            continue
        if mode in policy.dropped_modes:
            reasons.append(f"dropped_{hit.kind.value}:{hit.value}")
            drop = True
        elif mode in policy.flagged_modes:
            reasons.append(f"lost_{hit.kind.value}:{hit.value}")
    return VoiceLockVerdict(violated=bool(reasons) or drop, reasons=tuple(reasons), drop=drop)


def _span_traits(text: str) -> Iterator[VoiceTraitHit]:
    return iter(find_voice_traits(text))


def segment_change_ratio_ratio_threshold(mode: CheckMode) -> float:
    """Max share of a segment the model may touch before VoiceLock trips."""
    return _RATIO_THRESHOLD[mode]


_RATIO_THRESHOLD: dict[CheckMode, float] = {
    CheckMode.GRAMMAR_ONLY: 0.35,
    CheckMode.BALANCED: 0.50,
    CheckMode.LEARNING: 0.50,
    CheckMode.POLISH: 0.85,
}
