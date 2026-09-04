"""Request contracts. Unknown fields are rejected, never silently dropped."""

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from grammar_checker.languages import ALL_DIALECTS, LANGUAGE_REGISTRY
from grammar_checker.schemas.enums import CheckMode, WritingIntent

_PROTECTED_TERM_MAX = 100
_STYLE_RULE_MAX = 300


class CheckRequest(BaseModel):
    """POST /v1/grammar/check body."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)
    language: str = "auto"
    dialect: str = "auto"
    mode: CheckMode = CheckMode.BALANCED
    intent: WritingIntent = WritingIntent.GENERAL
    target_tone: str | None = Field(default=None, max_length=200)
    protected_terms: list[str] = Field(default_factory=list, max_length=50)
    custom_style_rules: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("text")
    @classmethod
    def _text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must contain non-whitespace content")
        return value

    @field_validator("language")
    @classmethod
    def _language_supported(cls, value: str) -> str:
        if value != "auto" and value not in LANGUAGE_REGISTRY:
            raise ValueError(f"unsupported language: {value}")
        return value

    @field_validator("dialect")
    @classmethod
    def _dialect_supported(cls, value: str) -> str:
        if value != "auto" and value not in ALL_DIALECTS:
            raise ValueError(f"unsupported dialect: {value}")
        return value

    @field_validator("protected_terms", "custom_style_rules", mode="after")
    @classmethod
    def _strip_items(cls, value: list[str], info: ValidationInfo) -> list[str]:
        max_len = _PROTECTED_TERM_MAX if info.field_name == "protected_terms" else _STYLE_RULE_MAX
        cleaned = [item.strip() for item in value if item.strip()]
        for item in cleaned:
            if len(item) > max_len:
                raise ValueError(f"items are limited to {max_len} characters")
        return cleaned

    @model_validator(mode="after")
    def _tone_not_blank(self) -> "CheckRequest":
        if self.target_tone is not None and not self.target_tone.strip():
            self.target_tone = None
        return self


class FeedbackRequest(BaseModel):
    """POST /v1/grammar/feedback body.

    Deliberately contains NO text fields: the caller identifies a correction
    by its anonymous ID. ``extra="forbid"`` guarantees text cannot be
    smuggled in under any other name.
    """

    model_config = ConfigDict(extra="forbid")

    correction_id: str = Field(pattern=r"^[a-f0-9]{24}$")
    action: str = Field(pattern=r"^(accepted|rejected|ignored)$")
    reason: str | None = Field(
        default=None,
        pattern=r"^(incorrect_correction|changed_meaning|style_preference|false_positive|other)$",
    )
    request_id: str | None = Field(default=None, max_length=64)
