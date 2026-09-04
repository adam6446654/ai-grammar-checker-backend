"""Response contracts. Corrections carry exact offsets into the original."""

from pydantic import BaseModel, ConfigDict, Field

from grammar_checker.schemas.enums import (
    CheckMode,
    CorrectionCategory,
    ReviewLevel,
    WritingIntent,
)


class CorrectionOut(BaseModel):
    """One exact, verified edit.

    ``start``/``end`` are absolute character offsets into the original
    ``text``; ``original[start:end]`` replaced by ``replacement`` yields the
    corrected text deterministically.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="Stable anonymous HMAC-derived correction ID.")
    segment_id: str
    start: int
    end: int
    original: str
    replacement: str
    category: CorrectionCategory
    level: ReviewLevel
    explanation: str
    rule_id: str = ""
    meaning_guard: bool = Field(
        default=False, description="Meaning Guard flagged this edit for review."
    )
    voicelock: bool = Field(default=False, description="VoiceLock flagged this edit for review.")


class SegmentOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    start: int
    end: int
    unchanged: bool


class CheckResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str
    provider: str
    model: str
    mode: CheckMode
    dialect: str
    intent: WritingIntent
    change_ratio: float = Field(ge=0.0, le=1.0)
    corrected_text: str
    corrections: list[CorrectionOut] = Field(default_factory=list)
    segments: list[SegmentOut] = Field(default_factory=list)
    degraded_segments: list[str] = Field(
        default_factory=list,
        description="Segments where VoiceLock rejected an invasive rewrite.",
    )
    dropped_corrections: int = Field(
        default=0,
        description="Corrections removed by protection/guard policies.",
    )


class LanguageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    name: str
    dialects: list[str]


class MetaLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_text_chars: int
    rate_limit_per_minute: int
    rate_limit_per_day: int


class MetaResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    modes: list[str]
    intents: list[str]
    categories: list[str]
    levels: list[str]
    dialects: list[str]
    languages: list[LanguageOut]
    limits: MetaLimits
    features: list[str]


class FeedbackResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = "received"
