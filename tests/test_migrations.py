"""Alembic migrations: the feedback schema is created by upgrade, not create_all."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

_REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def alembic_cfg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Config:
    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'mig.db'}")
    monkeypatch.setenv("PROVIDER_MODE", "test")
    monkeypatch.setenv("CORRECTION_ID_SECRET", "test-correction-secret")
    from grammar_checker.config import get_settings

    get_settings.cache_clear()
    cfg = Config(str(_REPO_ROOT / "alembic.ini"))
    # Keep the alembic.ini logging config from clobbering test logging.
    cfg.attributes["configure_logger"] = False
    return cfg


def test_upgrade_creates_feedback_schema(alembic_cfg: Config, tmp_path: Path) -> None:
    command.upgrade(alembic_cfg, "head")

    db_path = tmp_path / "mig.db"
    connection = sqlite3.connect(str(db_path))
    try:
        columns = {
            row[1]: row[4]  # name -> dflt_value
            for row in connection.execute("PRAGMA table_info(feedback)")
        }
        assert set(columns) >= {
            "id",
            "correction_id",
            "action",
            "reason",
            "category",
            "provider",
            "model",
            "mode",
            "dialect",
            "request_id",
            "created_at",
        }
        # created_at is server-side only: inserts never supply it.
        assert columns["created_at"] is not None
        connection.execute(
            "INSERT INTO feedback"
            " (id, correction_id, action, category, provider, model, mode, dialect)"
            " VALUES ('f-1', 'c-1', 'accepted', 'grammar', 'test', 'm', 'balanced', 'en-US')"
        )
        connection.commit()
        created = connection.execute("SELECT created_at FROM feedback WHERE id = 'f-1'").fetchone()
        assert created is not None and created[0] is not None
    finally:
        connection.close()


def test_downgrade_removes_feedback_schema(alembic_cfg: Config, tmp_path: Path) -> None:
    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "base")

    connection = sqlite3.connect(str(tmp_path / "mig.db"))
    try:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        connection.close()
    assert "feedback" not in tables
