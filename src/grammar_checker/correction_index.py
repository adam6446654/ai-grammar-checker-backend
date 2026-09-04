"""Bounded in-memory index from correction IDs to non-content metadata.

Feedback submissions identify a correction by its anonymous ID. To record
which provider/model/mode/dialect/category produced it without persisting
any text, the orchestrator registers each emitted correction's metadata
here. Entries are metadata only (never text, never offsets); the map is
LRU-bounded and process-local, so a miss degrades to ``unknown``.
"""

from collections import OrderedDict
from typing import Final

from grammar_checker.schemas.enums import CheckMode, CorrectionCategory

_UNKNOWN = "unknown"

_MAX_ENTRIES: Final = 50_000


class CorrectionMeta:
    __slots__ = ("category", "dialect", "mode", "model", "provider")

    def __init__(
        self,
        provider: str,
        model: str,
        mode: str,
        dialect: str,
        category: str,
    ) -> None:
        self.provider = provider
        self.model = model
        self.mode = mode
        self.dialect = dialect
        self.category = category


class CorrectionIndex:
    def __init__(self, max_entries: int = _MAX_ENTRIES) -> None:
        self._entries: OrderedDict[str, CorrectionMeta] = OrderedDict()
        self._max_entries = max_entries

    def register(
        self,
        correction_id: str,
        *,
        provider: str,
        model: str,
        mode: CheckMode,
        dialect: str,
        category: CorrectionCategory,
    ) -> None:
        self._entries[correction_id] = CorrectionMeta(
            provider=provider,
            model=model,
            mode=mode.value,
            dialect=dialect,
            category=category.value,
        )
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def lookup(self, correction_id: str) -> CorrectionMeta | None:
        meta = self._entries.pop(correction_id, None)
        if meta is None:
            return None
        # Re-insert so recently-used IDs stay fresh.
        self._entries[correction_id] = meta
        return meta
