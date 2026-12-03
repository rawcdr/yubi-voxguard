"""Environment-based application configuration using Pydantic Settings."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["development", "staging", "production", "test"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Application settings loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = Field(default="VoxGuard", min_length=1)
    app_env: AppEnv = Field(default="development")
    debug: bool = Field(default=True)

    groq_api_key: SecretStr | None = Field(default=None)
    groq_llm_model: str = Field(default="openai/gpt-oss-120b", min_length=1)
    groq_stt_model: str = Field(default="whisper-large-v3-turbo", min_length=1)

    llm_evaluation_timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)
    llm_evaluation_max_retries: int = Field(default=2, ge=0, le=5)
    llm_evaluation_temperature: float = Field(default=0.0, ge=0.0, le=1.0)
    llm_evaluation_max_tokens: int = Field(default=1200, ge=128, le=8192)
    llm_evaluation_max_transcript_chars: int = Field(default=24000, ge=500, le=200000)
    llm_prompt_version: str = Field(default="semantic-judge-v1.0", min_length=1)

    audio_max_file_size_mb: int = Field(default=25, ge=1, le=500)
    audio_max_duration_seconds: int = Field(default=1800, ge=1, le=14400)
    audio_temp_directory: str | None = Field(default=None)
    transcription_timeout_seconds: float = Field(default=60.0, gt=0.0, le=600.0)
    transcription_max_retries: int = Field(default=2, ge=0, le=5)

    database_url: str = Field(default="sqlite:///./voxguard.db", min_length=1)
    redis_url: str = Field(default="redis://localhost:6379/0", min_length=1)

    log_level: LogLevel = Field(default="INFO")

    @field_validator("app_env", mode="before")
    @classmethod
    def _normalize_app_env(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("groq_api_key", "audio_temp_directory", mode="before")
    @classmethod
    def _empty_optional_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator(
        "app_name",
        "groq_llm_model",
        "groq_stt_model",
        "llm_prompt_version",
        "database_url",
        "redis_url",
        mode="before",
    )
    @classmethod
    def _strip_non_empty_strings(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @property
    def has_groq_api_key(self) -> bool:
        """Return True when a non-empty Groq API key is configured."""
        return self.groq_api_key is not None and bool(self.groq_api_key.get_secret_value().strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached validated application settings."""
    return Settings()
