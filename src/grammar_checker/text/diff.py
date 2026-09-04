"""Local diff and edit reconstruction.

The LLM never provides character offsets. This module derives exact edits by
token-level alignment between the original segment and the corrected text
the model returned. Protected spans are tokenized atomically so an edit can
never straddle one. All offsets are computed here, deterministically.
"""

import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

_TOKEN_RE = re.compile(r"\s+|[\w'’-]+|[^\w\s]", re.UNICODE)


@dataclass(frozen=True)
class Token:
    start: int
    end: int
    text: str
    protected: bool


@dataclass(frozen=True)
class RawEdit:
    """A relative-offset replacement proposal within one segment."""

    start: int
    end: int
    original: str
    replacement: str


def tokenize(text: str, protected_ranges: Sequence[tuple[int, int]] = ()) -> list[Token]:
    """Split text into diff tokens; protected ranges become single tokens."""
    tokens: list[Token] = []
    ranges = sorted(protected_ranges)
    idx = 0
    range_idx = 0
    while idx < len(text):
        if range_idx < len(ranges) and ranges[range_idx][0] == idx:
            start, end = ranges[range_idx]
            end = min(end, len(text))
            if end > start:
                tokens.append(Token(start, end, text[start:end], True))
                idx = end
            range_idx += 1
            continue
        if range_idx < len(ranges) and ranges[range_idx][0] < idx:
            range_idx += 1
            continue
        match = _TOKEN_RE.match(text, idx)
        if match is None:
            idx += 1
            continue
        tokens.append(Token(match.start(), match.end(), match.group(0), False))
        idx = match.end()
    return tokens


def diff_segment(
    original: str,
    corrected: str,
    protected_ranges: Sequence[tuple[int, int]] = (),
) -> list[RawEdit]:
    """Compute minimal non-overlapping edits turning ``original`` into
    ``corrected``. Boundary whitespace is excluded from edits so spacing is
    never reported as a change."""
    orig_tokens = tokenize(original, protected_ranges)
    corr_tokens = tokenize(corrected)
    matcher = SequenceMatcher(
        a=[t.text for t in orig_tokens],
        b=[t.text for t in corr_tokens],
        autojunk=False,
    )
    edits: list[RawEdit] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        while (
            i2 > i1
            and j2 > j1
            and orig_tokens[i2 - 1].text.isspace()
            and corr_tokens[j2 - 1].text.isspace()
        ):
            i2 -= 1
            j2 -= 1
        while (
            i1 < i2
            and j1 < j2
            and orig_tokens[i1].text.isspace()
            and corr_tokens[j1].text.isspace()
        ):
            i1 += 1
            j1 += 1
        orig_text = "".join(t.text for t in orig_tokens[i1:i2])
        repl_text = "".join(t.text for t in corr_tokens[j1:j2])
        if orig_text == repl_text:
            continue
        if not orig_text.strip() and not repl_text.strip():
            continue
        if i1 < i2:
            start, end = orig_tokens[i1].start, orig_tokens[i2 - 1].end
        else:
            anchor = orig_tokens[i1].start if i1 < len(orig_tokens) else len(original)
            start, end = anchor, anchor
        edits.append(RawEdit(start, end, orig_text, repl_text))
    return edits


def apply_edits(original: str, edits: Sequence[RawEdit]) -> str:
    """Apply relative-offset edits to ``original``.

    Raises ``ValueError`` on overlapping ranges - callers must resolve
    overlaps before calling; this is a defensive invariant, not a normal
    path.
    """
    ordered = sorted(edits, key=lambda e: (e.start, e.end))
    for prev, curr in itertools.pairwise(ordered):
        if curr.start < prev.end and not (prev.start == prev.end == curr.start):
            raise ValueError(
                f"overlapping edits at [{prev.start},{prev.end}) and [{curr.start},{curr.end})"
            )
    result = original
    for edit in reversed(ordered):
        result = result[: edit.start] + edit.replacement + result[edit.end :]
    return result


def change_ratio(original_len: int, edits: Sequence[RawEdit]) -> float:
    """Deterministic share of text touched by the edits, in [0.0, 1.0]."""
    if original_len <= 0:
        return 0.0
    touched = sum(max(len(e.original), len(e.replacement)) for e in edits)
    return min(1.0, touched / original_len)
