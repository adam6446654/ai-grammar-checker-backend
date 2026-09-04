"""Language abstraction and English dialect handling.

Adding a language means registering a :class:`LanguageProfile` here; no
provider code changes. ``auto`` dialects resolve through a deterministic
marker-based detector rather than a paid API call.
"""

from dataclasses import dataclass
from typing import Final

_ENGLISH_DIALECTS: Final[tuple[str, ...]] = (
    "en-US",
    "en-GB",
    "en-CA",
    "en-AU",
    "en-IN",
)


@dataclass(frozen=True)
class LanguageProfile:
    code: str
    name: str
    dialects: tuple[str, ...]
    default_dialect: str
    # Prompt fragment describing the language's conventions.
    guidance: str


ENGLISH: Final = LanguageProfile(
    code="en",
    name="English",
    dialects=_ENGLISH_DIALECTS,
    default_dialect="en-US",
    guidance=(
        "Apply Standard English grammar for the requested dialect. Preserve "
        "the author's contractions, slang, casual phrasing, and tone unless "
        "they are actual errors."
    ),
)

LANGUAGE_REGISTRY: Final[dict[str, LanguageProfile]] = {"en": ENGLISH}

ALL_DIALECTS: Final[tuple[str, ...]] = _ENGLISH_DIALECTS


def resolve_language(code: str) -> LanguageProfile:
    """Map a request language code (or ``auto``) to a concrete profile."""
    if code == "auto" or code not in LANGUAGE_REGISTRY:
        return ENGLISH
    return LANGUAGE_REGISTRY[code]


_BRITISH_MARKERS: Final[tuple[str, ...]] = (
    "colour",
    "centre",
    "organise",
    "realise",
    "behaviour",
    "favour",
    "favourite",
    "neighbour",
    "travelling",
    "licence",
    "defence",
    "grey",
    "metre",
    "theatre",
    "cheque",
    "programme",
    "apologise",
    "recognise",
)
_AMERICAN_MARKERS: Final[tuple[str, ...]] = (
    "color",
    "center",
    "organize",
    "realize",
    "behavior",
    "favor",
    "favorite",
    "neighbor",
    "traveling",
    "license",
    "defense",
    "gray",
    "meter",
    "theater",
    "check",
    "program",
    "apologize",
    "recognize",
)


def detect_english_dialect(text: str) -> str:
    """Best-effort dialect detection from spelling markers; defaults en-US."""
    lowered = text.lower()
    british = sum(marker in lowered for marker in _BRITISH_MARKERS)
    american = sum(marker in lowered for marker in _AMERICAN_MARKERS)
    if british > american:
        return "en-GB"
    return "en-US"


def resolve_dialect(language_code: str, dialect: str, text: str) -> str:
    """Resolve the concrete dialect for a request.

    ``auto`` dialect falls back to the language default, refined by the
    marker-based detector for English. Invalid dialects fall back to the
    language default as well (request validation normally rejects them).
    """
    profile = resolve_language(language_code)
    if dialect in profile.dialects:
        return dialect
    if language_code in ("auto", "en"):
        return detect_english_dialect(text)
    return profile.default_dialect
