"""Settings read from the environment or .env."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    # None lets ingest, tests and the UI run without a key. The LLM client must fail clearly.
    llm_model: str | None = None
    gemini_api_key: SecretStr | None = None
    llm_api_key: SecretStr | None = None  # any other provider
    llm_api_base: str | None = None
    llm_timeout_seconds: float = Field(default=120, gt=0)
    llm_max_retries: int = Field(default=3, ge=0)  # rate limits and outages
    llm_validation_retries: int = Field(default=2, ge=0)
    llm_requests_per_minute: int | None = Field(default=None, gt=0)
    llm_requests_per_day: int | None = Field(default=None, gt=0)
    llm_cache_enabled: bool = True
    llm_cache_dir: Path = Path("data/cache/llm")
    compliance_batch_size: int = Field(default=8, gt=0)

    database_url: str = "sqlite:///data/switchyard.db"
    checkpoint_db: Path = Path("data/checkpoints.db")
    files_dir: Path = Path("data/files")
    cache_dir: Path = Path("data/cache")
    traces_dir: Path = Path("data/traces")

    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str | None = None

    @field_validator("llm_model")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        return value.strip() or None if value else None


@lru_cache
def get_settings() -> Settings:
    return Settings()
