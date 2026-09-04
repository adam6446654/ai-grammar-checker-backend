"""POST /v1/grammar/feedback: metadata-only persistence of anonymous signals."""

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient


def _first_correction_id(client: TestClient) -> str:
    response = client.post("/v1/grammar/check", json={"text": "teh cat sat."})
    assert response.status_code == 200, response.text
    return str(response.json()["corrections"][0]["id"])


def _rows(tmp_path: Path) -> list[sqlite3.Row]:
    connection = sqlite3.connect(str(tmp_path / "api.db"))
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute("SELECT * FROM feedback").fetchall()
    finally:
        connection.close()


def test_feedback_persists_metadata_with_provider_context(
    client: TestClient, tmp_path: Path
) -> None:
    correction_id = _first_correction_id(client)
    response = client.post(
        "/v1/grammar/feedback",
        json={
            "correction_id": correction_id,
            "action": "accepted",
            "reason": "false_positive",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"status": "received"}

    rows = _rows(tmp_path)
    assert len(rows) == 1
    row = rows[0]
    assert row["correction_id"] == correction_id
    assert row["action"] == "accepted"
    assert row["reason"] == "false_positive"
    assert row["category"] == "spelling"  # enriched from the check-time index
    assert row["provider"] == "test"
    assert row["model"] == "deterministic-test-model"
    assert row["mode"] == "balanced"  # CheckRequest default
    assert row["dialect"]
    assert row["created_at"] is not None


def test_feedback_unknown_id_degrades_to_unknown(client: TestClient, tmp_path: Path) -> None:
    response = client.post(
        "/v1/grammar/feedback",
        json={"correction_id": "a" * 24, "action": "rejected"},
    )
    assert response.status_code == 200
    row = _rows(tmp_path)[0]
    assert row["provider"] == "unknown"
    assert row["model"] == "unknown"
    assert row["mode"] == "unknown"
    assert row["category"] == "unknown"
    assert row["reason"] is None


def test_feedback_rejects_malformed_correction_id(client: TestClient) -> None:
    response = client.post(
        "/v1/grammar/feedback",
        json={"correction_id": "NOT-A-CORRECTION-ID", "action": "accepted"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_feedback_rejects_unknown_action_and_reason(client: TestClient) -> None:
    base = {"correction_id": "a" * 24}
    for body in (
        {**base, "action": "loved_it"},
        {**base, "action": "accepted", "reason": "because"},
    ):
        response = client.post("/v1/grammar/feedback", json=body)
        assert response.status_code == 422


def test_feedback_cannot_carry_document_text(client: TestClient) -> None:
    # extra="forbid" means a full document can never be smuggled in.
    response = client.post(
        "/v1/grammar/feedback",
        json={
            "correction_id": "a" * 24,
            "action": "accepted",
            "document": "The full submitted text must never be storable here.",
        },
    )
    assert response.status_code == 422
