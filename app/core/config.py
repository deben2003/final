"""Application settings, loaded from environment variables and .env."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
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

    import_storage_dir: str = "storage/imports"
    import_chunk_size: int = 500
    import_max_bytes: int = 50 * 1024 * 1024

    mock_failure_rate: float = Field(default=0.1, ge=0.0, le=1.0)
    mock_bounce_rate: float = Field(default=0.05, ge=0.0, le=1.0)
    mock_permanent_failure_rate: float = Field(default=0.25, ge=0.0, le=1.0)
    mock_random_seed: int = 1234

    worker_max_attempts: int = 5
    worker_batch_size: int = 100
    worker_backoff_base_seconds: float = 30.0
    worker_backoff_max_seconds: float = 3600.0
    worker_rate_per_second: float = 50.0
    worker_stuck_after_seconds: int = 300

    webhook_secret: str = "local-dev-only-webhook-secret"

    report_storage_dir: str = "storage/reports"
    report_process_timeout_seconds: int = 120
    ab_min_sample: int = 1000
    ab_z_threshold: float = 1.96


@lru_cache
def get_settings() -> Settings:
    """Return the single settings instance for this process."""
    return Settings()
