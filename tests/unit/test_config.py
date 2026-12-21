"""Configuration: defaults, production hardening, env parsing."""

from typing import Any

import pytest
from pydantic import ValidationError

from grammar_checker.config import Settings


def _make(env: dict[str, str]) -> Settings:
    return Settings(_env_file=None, **env)  # type: ignore[arg-type]


def test_local_defaults_load() -> None:
    settings = _make({})
    assert settings.env == "local"
    assert settings.max_text_chars == 12_000
    assert settings.provider_mode == "live"
    assert settings.openai_model == "gpt-5.6-luna"
    assert settings.gemini_model == "gemini-3.5-flash-lite"


def test_configured_flags_follow_keys() -> None:
    settings = _make({"OPENAI_API_KEY": "sk-test"})
    assert settings.openai_configured
    assert not settings.gemini_configured


def test_comma_lists_split() -> None:
    settings = _make({"CORS_ORIGINS": "https://a.example, https://b.example"})
    assert settings.cors_origins == ["https://a.example", "https://b.example"]


def test_production_requires_hardening() -> None:
    missing_cors = {
        "ENV": "production",
        "CORRECTION_ID_SECRET": "x" * 32,
        "INTERNAL_API_KEY": "k",
        "OPENAI_API_KEY": "sk-test",
    }
    with pytest.raises(ValidationError):
        _make(missing_cors)  # CORS_ORIGINS absent

    hardened = {
        **missing_cors,
        "CORS_ORIGINS": "https://app.example",
    }
    assert _make(hardened).env == "production"


def test_production_rejects_dev_secret() -> None:
    with pytest.raises(ValidationError):
        _make(
            {
                "ENV": "production",
                "CORS_ORIGINS": "https://app.example",
                "INTERNAL_API_KEY": "k",
                "OPENAI_API_KEY": "sk-test",
            }
        )


@pytest.fixture(autouse=True)
def _isolate_from_ci_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Settings reads real environment variables for fields a test does not
    # pass explicitly, so CI values would leak into these tests.
    for name in ("ENV", "PROVIDER_MODE", "CORRECTION_ID_SECRET", "DATABASE_URL", "REDIS_URL"):
        monkeypatch.delenv(name, raising=False)


def test_production_requires_a_provider_key() -> None:
    with pytest.raises(ValidationError):
        _make(
            {
                "ENV": "production",
                "CORS_ORIGINS": "https://app.example",
                "CORRECTION_ID_SECRET": "x" * 32,
                "INTERNAL_API_KEY": "k",
            }
        )


def test_secrets_are_not_repr_leaked() -> None:
    settings = _make({"OPENAI_API_KEY": "sk-super-secret"})
    assert "sk-super-secret" not in repr(settings)
    assert "sk-super-secret" not in str(settings.model_dump())


def test_limits_have_bounds() -> None:
    with pytest.raises(ValidationError):
        _make({"MAX_TEXT_CHARS": "0"})
    with pytest.raises(ValidationError):
        _make({"PROVIDER_MAX_ATTEMPTS": "9"})


@pytest.mark.parametrize("mode", ["live", "test"])
def test_provider_mode_literal(mode: str) -> None:
    assert _make({"PROVIDER_MODE": mode}).provider_mode == mode


def test_invalid_provider_mode_rejected() -> None:
    with pytest.raises(ValidationError):
        _make({"PROVIDER_MODE": "yolo"})


def test_secretstr_keys_never_expose_via_properties() -> None:
    settings = _make({"INTERNAL_API_KEY": "internal-123"})
    internal: Any = settings.internal_api_key
    assert internal.get_secret_value() == "internal-123"
