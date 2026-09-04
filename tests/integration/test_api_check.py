"""POST /v1/grammar/check over the real app with the deterministic provider."""

import re
from typing import Any

from fastapi.testclient import TestClient

from grammar_checker.text.diff import RawEdit, apply_edits

_ID24 = re.compile(r"^[0-9a-f]{24}$")


def _check(client: TestClient, body: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/v1/grammar/check", json=body)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def test_check_returns_scripted_corrections(client: TestClient) -> None:
    data = _check(client, {"text": "teh cat sat here.", "mode": "grammar_only"})

    assert data["provider"] == "test"
    assert data["model"] == "deterministic-test-model"
    assert data["mode"] == "grammar_only"
    assert data["request_id"]
    assert len(data["corrections"]) == 1
    correction = data["corrections"][0]
    assert (correction["original"], correction["replacement"]) == ("teh ", "the ")
    assert correction["category"] == "spelling"
    assert correction["level"] == "safe"
    assert correction["segment_id"] == "seg-0001"
    assert _ID24.match(correction["id"])
    # Offsets are absolute and reconstruct the corrected text exactly.
    text = "teh cat sat here."
    assert text[correction["start"] : correction["end"]] == correction["original"]
    rebuilt = apply_edits(
        text,
        [
            RawEdit(c["start"], c["end"], c["original"], c["replacement"])
            for c in data["corrections"]
        ],
    )
    assert rebuilt == data["corrected_text"] == "the cat sat here."


def test_check_reports_segments_and_ratio(client: TestClient) -> None:
    data = _check(client, {"text": "All good here."})
    assert data["corrections"] == []
    assert data["corrected_text"] == "All good here."
    assert data["change_ratio"] == 0.0
    assert data["segments"] == [{"id": "seg-0001", "start": 0, "end": 14, "unchanged": True}]
    assert data["degraded_segments"] == []
    assert data["dropped_corrections"] == 0


def test_check_honors_protected_terms(client: TestClient) -> None:
    data = _check(
        client,
        {"text": "teh BobSonic sat.", "protected_terms": ["BobSonic"]},
    )
    assert data["corrected_text"] == "the BobSonic sat."
    assert all(c["replacement"] != "BobSonic" for c in data["corrections"])


def test_check_rejects_blank_text_with_validation_envelope(client: TestClient) -> None:
    response = client.post("/v1/grammar/check", json={"text": "   "})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["request_id"]


def test_check_rejects_oversized_text(client: TestClient) -> None:
    response = client.post("/v1/grammar/check", json={"text": "a" * 12_001})
    assert response.status_code == 413
    body = response.json()
    assert body["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert body["error"]["details"]["max_text_chars"] == 12_000


def test_check_rejects_unknown_fields(client: TestClient) -> None:
    response = client.post("/v1/grammar/check", json={"text": "Hello.", "document": "sneaky"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_check_rejects_invalid_mode(client: TestClient) -> None:
    response = client.post("/v1/grammar/check", json={"text": "Hello.", "mode": "yolo"})
    assert response.status_code == 422
