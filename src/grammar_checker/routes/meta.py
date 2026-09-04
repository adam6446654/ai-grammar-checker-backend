"""Service metadata: capabilities and limits advertised to clients."""

from fastapi import APIRouter

from grammar_checker import __version__
from grammar_checker.deps import SettingsDep
from grammar_checker.languages import LANGUAGE_REGISTRY
from grammar_checker.schemas.enums import (
    CheckMode,
    CorrectionCategory,
    ReviewLevel,
    WritingIntent,
)
from grammar_checker.schemas.responses import (
    LanguageOut,
    MetaLimits,
    MetaResponse,
)

router = APIRouter(prefix="/v1/meta", tags=["meta"])

_FEATURES: list[str] = [
    "voicelock",
    "meaning_guard",
    "protected_spans",
    "learning_mode",
    "custom_style_rules",
    "dialects",
]


@router.get("", response_model=MetaResponse, summary="Service capabilities")
async def meta(settings: SettingsDep) -> MetaResponse:
    return MetaResponse(
        version=__version__,
        modes=[mode.value for mode in CheckMode],
        intents=[intent.value for intent in WritingIntent],
        categories=[category.value for category in CorrectionCategory],
        levels=[level.value for level in ReviewLevel],
        dialects=sorted(
            {dialect for profile in LANGUAGE_REGISTRY.values() for dialect in profile.dialects}
        ),
        languages=[
            LanguageOut(code=p.code, name=p.name, dialects=sorted(p.dialects))
            for p in LANGUAGE_REGISTRY.values()
        ],
        limits=MetaLimits(
            max_text_chars=settings.max_text_chars,
            rate_limit_per_minute=settings.rate_limit_per_minute,
            rate_limit_per_day=settings.rate_limit_per_day,
        ),
        features=_FEATURES,
    )
