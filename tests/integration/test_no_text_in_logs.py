"""No user text, corrected text, or credentials may ever reach the logs."""

import json
import logging
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from grammar_checker.logging_setup import JsonFormatter

_SECRET_MARKER = "sk-abcdefghijklmnop1234567890"
_TEXT_MARKER = "Zzyqq the quick brown fox jumped over Zzyqq"


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


@pytest.fixture
def capture(client: TestClient) -> Iterator[_Capture]:
    # configure_logging (during lifespan startup) clears root handlers, so the
    # capture must attach after the client context has started the app.
    handler = _Capture()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield handler
    finally:
        root.removeHandler(handler)


def test_check_request_never_logs_text_or_authorization(
    client: TestClient, capture: _Capture
) -> None:
    response = client.post(
        "/v1/grammar/check",
        json={"text": f"teh {_TEXT_MARKER}."},
        headers={"authorization": f"Bearer {_SECRET_MARKER}"},
    )
    assert response.status_code == 200

    logged = "\n".join(capture.lines)
    assert _TEXT_MARKER not in logged
    assert "Zzyqq" not in logged
    assert _SECRET_MARKER not in logged
    assert "Bearer" not in logged
    assert logged  # the request did produce structured logs


def test_feedback_never_logs_correction_payload(client: TestClient, capture: _Capture) -> None:
    check = client.post("/v1/grammar/check", json={"text": "teh cat."})
    correction_id = check.json()["corrections"][0]["id"]
    response = client.post(
        "/v1/grammar/feedback",
        json={"correction_id": correction_id, "action": "accepted"},
    )
    assert response.status_code == 200

    assert capture.lines, "expected logs for the feedback flow"
    for line in capture.lines:
        payload = json.loads(line)
        assert "text" not in payload.get("fields", {})


def test_scrub_redacts_key_material_inline() -> None:
    record = logging.LogRecord(
        name="t",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="startup",
        args=(),
        exc_info=None,
    )
    record.fields = {"note": f"key={_SECRET_MARKER} and Authorization: Bearer abc123def456"}
    formatted = JsonFormatter().format(record)
    assert _SECRET_MARKER not in formatted
    assert "abc123def456" not in formatted
    assert "[REDACTED]" in formatted
