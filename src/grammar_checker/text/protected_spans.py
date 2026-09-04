"""Protected-span detection.

Protected spans are regions whose exact content must survive correction
untouched. Detection is deterministic backend code - the LLM is never
trusted to protect anything by itself. Spans are matched on the full text
first, then consulted by segmentation (fenced code becomes non-checkable)
and by the diff/edit validation pipeline (edits may never overlap a span).
"""

import re
from collections.abc import Sequence
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict


class ProtectedSpanKind(StrEnum):
    CODE_FENCE = "code_fence"
    CODE_INLINE = "code_inline"
    URL = "url"
    EMAIL = "email"
    PATH = "path"
    ENV_VAR = "env_var"
    PLACEHOLDER = "placeholder"
    HASH = "hash"
    MD_LINK_DEST = "md_link_dest"
    USER_TERM = "user_term"


class ProtectedSpan(BaseModel):
    """A half-open ``[start, end)`` character range of protected text."""

    model_config = ConfigDict(frozen=True)

    start: int
    end: int
    kind: ProtectedSpanKind
    text: str


class ProtectionResult(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    spans: tuple[ProtectedSpan, ...]


_FENCED_CODE: Final = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
_INLINE_CODE: Final = re.compile(r"`[^`\n]+`")
_URL: Final = re.compile(r"(?:https?://|www\.)[^\s<>\"')\]]+", re.IGNORECASE)
_EMAIL: Final = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_MD_LINK_DEST: Final = re.compile(r"\]\(([^)\s]+)\)")
_ABSOLUTE_PATH: Final = re.compile(
    r"(?:[A-Za-z]:[\\/][^\s]*|~/(?:[^\s]*)|(?:\.{1,2}/)[^\s]*"
    r"|/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+)"
)
# Relative paths are only trusted when they end in a recognizable file
# extension; bare ``a/b`` sequences are too often normal prose ("24/7").
_RELATIVE_PATH: Final = re.compile(
    r"\b[\w.-]+(?:/[\w.-]+)*\.(?:py|js|jsx|ts|tsx|md|markdown|json|ya?ml|toml|txt|sh"
    r"|bash|zsh|html?|css|scss|env|cfg|conf|ini|go|rs|java|rb|php|sql|csv|tsv|xml|log"
    r"|lock|proto|graphql|ipynb|example)\b",
    re.IGNORECASE,
)
_ENV_VAR: Final = re.compile(
    r"\$\{[A-Za-z_][A-Za-z0-9_]*\}|\$[A-Z][A-Z0-9_]{2,}|%[A-Za-z_][A-Za-z0-9_]*%"
)
_PLACEHOLDER: Final = re.compile(
    r"\{\{[^{}\n]{1,80}\}\}"
    r"|\{[a-zA-Z_][a-zA-Z0-9_.-]{0,60}\}"
    r"|<[A-Z][A-Z0-9_]{2,40}>"
    r"|%[sdf]\b"
    r"|%[(][a-z_]+[)][sdf]"
)
_HASH: Final = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
    r"|\b[0-9a-fA-F]{16,64}\b"
)

_PATTERNS: Final[tuple[tuple[ProtectedSpanKind, re.Pattern[str]], ...]] = (
    (ProtectedSpanKind.CODE_FENCE, _FENCED_CODE),
    (ProtectedSpanKind.CODE_INLINE, _INLINE_CODE),
    (ProtectedSpanKind.URL, _URL),
    (ProtectedSpanKind.EMAIL, _EMAIL),
    (ProtectedSpanKind.MD_LINK_DEST, _MD_LINK_DEST),
    (ProtectedSpanKind.PATH, _ABSOLUTE_PATH),
    (ProtectedSpanKind.PATH, _RELATIVE_PATH),
    (ProtectedSpanKind.ENV_VAR, _ENV_VAR),
    (ProtectedSpanKind.PLACEHOLDER, _PLACEHOLDER),
    (ProtectedSpanKind.HASH, _HASH),
)


def find_protected_spans(text: str, user_terms: Sequence[str] = ()) -> ProtectionResult:
    """Detect all protected spans and return them merged and non-overlapping.

    When patterns overlap, the span that starts earlier (and, at equal
    position, the longer one) wins; losers are dropped. This keeps the
    invariant downstream code relies on: spans never intersect.
    """
    raw: list[ProtectedSpan] = []
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span()
            if end > start:
                raw.append(ProtectedSpan(start=start, end=end, kind=kind, text=match.group(0)))
    raw.extend(_user_term_spans(text, user_terms))

    accepted: list[ProtectedSpan] = []
    for span in sorted(raw, key=lambda s: (s.start, -(s.end - s.start))):
        if accepted and span.start < accepted[-1].end:
            continue
        accepted.append(span)
    return ProtectionResult(spans=tuple(accepted))


def _user_term_spans(text: str, user_terms: Sequence[str]) -> list[ProtectedSpan]:
    """Locate caller-supplied protected terminology as literal spans."""
    spans: list[ProtectedSpan] = []
    for term in sorted({t for t in user_terms if t}, key=len, reverse=True):
        for match in re.finditer(re.escape(term), text):
            spans.append(
                ProtectedSpan(
                    start=match.start(),
                    end=match.end(),
                    kind=ProtectedSpanKind.USER_TERM,
                    text=term,
                )
            )
    return spans


def spans_in_range(spans: Sequence[ProtectedSpan], start: int, end: int) -> list[ProtectedSpan]:
    """Return the spans intersecting the ``[start, end)`` window."""
    return [s for s in spans if s.start < end and s.end > start]
