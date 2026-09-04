"""Application configuration.

Settings are read from environment variables (optionally a local ``.env``).
``get_settings()`` constructs the settings object on demand and caches it for
the process; never import a settings instance at module import time so tests
can control configuration via environment variables.
"""

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_DEV_CORRECTION_ID_SECRET = "dev-only-insecure-secret-do-not-use-in-production"

# Comma-separated env vars (CORS_ORIGINS="", TRUSTED_PROXIES="10.0.0.1/32")
# must reach the validator as raw strings: the default JSON decoding would
# reject empty or plain-comma values before the splitter ever runs.
_CommaList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    """All runtime configuration. Secrets come only from the environment."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["local", "production"] = "local"
    log_level: str = "INFO"

    cors_origins: _CommaList = Field(default_factory=list)
    trusted_proxies: _CommaList = Field(default_factory=list)
    internal_api_key: SecretStr | None = None

    max_text_chars: int = Field(default=12_000, ge=1)
    max_body_bytes: int = Field(default=200_000, ge=1)

    rate_limit_per_minute: int = Field(default=12, ge=1)
    rate_limit_per_day: int = Field(default=500, ge=1)

    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-5.6-luna"
    openai_timeout_seconds: float = Field(default=20.0, gt=0)

    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_seconds: float = Field(default=20.0, gt=0)

    # "live" makes real SDK calls; "test" swaps in the deterministic
    # in-process provider so local smoke tests and CI never need credentials.
    provider_mode: Literal["live", "test"] = "live"
    provider_max_attempts: int = Field(default=2, ge=1, le=4)

    circuit_breaker_failure_threshold: int = Field(default=5, ge=1)
    circuit_breaker_cooldown_seconds: int = Field(default=30, ge=1)

    redis_url: str = "redis://localhost:6379/0"
    database_url: str = "postgresql+psycopg://grammar:grammar@localhost:5432/grammar"

    correction_id_secret: SecretStr = SecretStr(_DEV_CORRECTION_ID_SECRET)

    @field_validator("cors_origins", "trusted_proxies", mode="before")
    @classmethod
    def _split_comma_list(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def _validate_production_hardening(self) -> "Settings":
        """Refuse insecure production configurations at startup, not at 3am."""
        if self.env == "production":
            if not self.cors_origins:
                raise ValueError("CORS_ORIGINS must be set in production")
            if self.correction_id_secret.get_secret_value() == _DEV_CORRECTION_ID_SECRET:
                raise ValueError("CORRECTION_ID_SECRET must be replaced in production")
            if self.internal_api_key is None:
                raise ValueError("INTERNAL_API_KEY must be set in production")
            if self.openai_api_key is None and self.gemini_api_key is None:
                raise ValueError("At least one provider API key is required in production")
        return self

    @property
    def openai_configured(self) -> bool:
        return self.openai_api_key is not None

    @property
    def gemini_configured(self) -> bool:
        return self.gemini_api_key is not None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Build (once per process) and return the settings singleton."""
    return Settings()
