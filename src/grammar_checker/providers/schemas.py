"""Authoritative LLM structured-output schemas.

These Pydantic models are the single source of truth for what a provider
must return; both the OpenAI and Gemini providers pass them as the JSON
Schema contract (Structured Outputs / response schema). The model never
supplies offsets - only segment IDs, corrected text, and edit claims; the
backend computes everything positional.
"""

from pydantic import BaseModel, ConfigDict, Field

from grammar_checker.schemas.enums import CorrectionCategory

# All fields are required (Structured Outputs strict mode has no optional
# fields); empty string means "not provided".


class LLMSegmentEdit(BaseModel):
    """One claimed correction inside one segment."""

    model_config = ConfigDict(extra="forbid")

    original: str = Field(
        min_length=1,
        max_length=2000,
        description="Exact substring copied verbatim from the segment text.",
    )
    replacement: str = Field(
        max_length=2000,
        description="What the exact substring should become.",
    )
    category: CorrectionCategory
    explanation: str = Field(
        default="",
        max_length=400,
        description="One short sentence: what was wrong and which rule applies.",
    )
    rule_id: str = Field(
        default="",
        max_length=40,
        description="Short stable grammar-rule slug, e.g. subject_verb_agreement.",
    )


class LLMSegmentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=32)
    corrected_text: str = Field(max_length=6000)
    edits: list[LLMSegmentEdit] = Field(default_factory=list, max_length=50)


class LLMCheckResult(BaseModel):
    """Top-level structured output: one entry per requested segment."""

    model_config = ConfigDict(extra="forbid")

    segments: list[LLMSegmentResult] = Field(max_length=200)
