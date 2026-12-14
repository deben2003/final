"""Application settings, loaded from environment variables and .env."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Marketing Operations API"
    version: str = "0.1.0"
    environment: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://mops:mops@127.0.0.1:5432/mops"
    test_database_url: str = "postgresql+asyncpg://mops:mops@127.0.0.1:5432/mops_test"
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_echo: bool = False

    jwt_secret: str = "local-dev-only-secret-change-me-before-deploying"
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 7
    api_key_pepper: str = "change-me-in-env"

    login_rate_limit: int = 5
    login_rate_window_seconds: int = 60


@lru_cache
def get_settings() -> Settings:
    """Return the single settings instance for this process."""
    return Settings()
