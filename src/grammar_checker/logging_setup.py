"""Structured JSON logging.

Log lines are single JSON objects on stdout with dotted event names
(``grammar.request.completed``). Submitted text, corrected text, provider raw
responses, and credentials are never logged - callers must pass only
non-content metadata (counts, IDs, categories, latencies). ``log_event``
is the single entry point so the no-content rule has one place to hold.
"""

import json
import logging
import re
from collections.abc import MutableMapping
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

# Defense-in-depth: scrub anything that looks like a credential even if a
# caller mistakenly passes it as a field value.
_SECRET_PATTERN = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{20,}|Bearer\s+[A-Za-z0-9._-]{8,})"
)


class JsonFormatter(logging.Formatter):
    """Render each record as one JSON object with request correlation."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        extra_fields: dict[str, Any] | None = getattr(record, "fields", None)
        if extra_fields:
            payload.update({key: _scrub(value) for key, value in extra_fields.items()})
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return _SECRET_PATTERN.sub("[REDACTED]", value)
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_scrub(item) for item in value]
    return value


class _FieldAdapter(logging.LoggerAdapter["logging.Logger"]):
    """Logger adapter carrying a structured ``fields`` dict on the record."""

    def process(
        self, msg: str, kwargs: MutableMapping[str, Any]
    ) -> tuple[str, MutableMapping[str, Any]]:
        extra = kwargs.get("extra", {})
        kwargs["extra"] = {"fields": extra}
        return msg, kwargs


def log_event(logger: logging.Logger, event: str, **fields: Any) -> None:
    """Emit a structured event with non-content metadata fields."""
    adapter = _FieldAdapter(logger, {})
    adapter.info(event, extra=fields)


def log_event_error(logger: logging.Logger, event: str, exc: BaseException, **fields: Any) -> None:
    """Emit a structured event with exception detail (traceback included)."""
    adapter = _FieldAdapter(logger, {})
    adapter.error(event, extra=fields, exc_info=exc)


def configure_logging(level: str) -> None:
    """Install the JSON formatter on the root logger exactly once."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())
    # uvicorn's own handlers would emit non-JSON lines; route them through root.
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
