"""Environment-based application configuration using Pydantic Settings."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["development", "staging", "production", "test"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_DISALLOWED_PROD_PASSWORDS = frozenset(
    {
        "password",
        "admin",
        "operator",
        "changeme",
        "secret",
        "dev-operator-pass",
        "voxguard",
        "12345678",
        "letmein",
    }
)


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
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_max_overflow: int = Field(default=20, ge=0, le=100)
    database_pool_timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)

    redis_url: str = Field(default="redis://localhost:6379/0", min_length=1)
    redis_socket_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    redis_connect_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)

    celery_broker_url: str | None = Field(default=None)
    evaluation_queue_name: str = Field(default="voxguard.evaluations", min_length=1)
    celery_worker_concurrency: int = Field(default=4, ge=1, le=64)
    celery_task_soft_time_limit_seconds: int = Field(default=90, ge=5, le=3600)
    celery_task_time_limit_seconds: int = Field(default=120, ge=10, le=7200)

    evaluation_job_max_attempts: int = Field(default=3, ge=1, le=10)
    evaluation_job_retry_base_seconds: float = Field(default=2.0, gt=0.0, le=300.0)
    evaluation_job_stale_running_seconds: int = Field(default=180, ge=10, le=86400)
    outbox_batch_size: int = Field(default=50, ge=1, le=500)
    outbox_poll_interval_seconds: float = Field(default=1.0, gt=0.1, le=60.0)
    outbox_max_attempts: int = Field(default=10, ge=1, le=100)
    worker_heartbeat_ttl_seconds: int = Field(default=30, ge=5, le=600)
    sync_semantic_failure_streak_limit: int = Field(default=5, ge=1, le=50)

    dashboard_auth_required: bool = Field(default=False)
    dashboard_admin_username: str = Field(default="operator", min_length=1)
    dashboard_admin_password: SecretStr | None = Field(default=None)
    dashboard_session_secret: SecretStr | None = Field(default=None)
    dashboard_session_previous_secrets: SecretStr | None = Field(default=None)
    dashboard_session_ttl_seconds: int = Field(default=3600, ge=60, le=86400)
    dashboard_cookie_secure: bool = Field(default=False)
    dashboard_login_max_attempts: int = Field(default=5, ge=1, le=50)
    dashboard_login_window_seconds: int = Field(default=300, ge=10, le=3600)
    dashboard_login_lockout_seconds: int = Field(default=300, ge=10, le=3600)
    cors_allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8080",
            "http://127.0.0.1:8080",
        ]
    )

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

    @field_validator(
        "groq_api_key",
        "audio_temp_directory",
        "celery_broker_url",
        "dashboard_admin_password",
        "dashboard_session_secret",
        "dashboard_session_previous_secrets",
        mode="before",
    )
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
        "evaluation_queue_name",
        "dashboard_admin_username",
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

    @property
    def effective_celery_broker_url(self) -> str:
        """Return Celery broker URL, defaulting to redis_url."""
        return self.celery_broker_url if self.celery_broker_url else self.redis_url

    @property
    def is_dashboard_auth_enforced(self) -> bool:
        """Return True when dashboard authentication is required or admin password is set."""
        has_password = self.dashboard_admin_password is not None and bool(
            self.dashboard_admin_password.get_secret_value().strip()
        )
        return self.dashboard_auth_required or has_password

    @property
    def previous_session_secrets(self) -> tuple[str, ...]:
        """Return non-empty rotated session verification secrets in verification order."""
        if self.dashboard_session_previous_secrets is None:
            return ()
        raw = self.dashboard_session_previous_secrets.get_secret_value()
        return tuple(part.strip() for part in raw.split(",") if part.strip())

    @model_validator(mode="after")
    def _validate_production_security(self) -> "Settings":
        """Fail fast when app_env=production runs with unsafe or missing security settings."""
        if self.app_env != "production":
            return self
        if self.debug:
            raise ValueError("DEBUG must be false when APP_ENV=production")
        if not self.dashboard_auth_required:
            raise ValueError("DASHBOARD_AUTH_REQUIRED must be true when APP_ENV=production")
        if self.dashboard_admin_password is None:
            raise ValueError("DASHBOARD_ADMIN_PASSWORD must be set when APP_ENV=production")
        pw = self.dashboard_admin_password.get_secret_value().strip()
        if len(pw) < 12 or pw.lower() in _DISALLOWED_PROD_PASSWORDS:
            raise ValueError(
                "DASHBOARD_ADMIN_PASSWORD must be >= 12 characters and non-default in production"
            )
        if self.dashboard_session_secret is None:
            raise ValueError("DASHBOARD_SESSION_SECRET must be set when APP_ENV=production")
        secret = self.dashboard_session_secret.get_secret_value().strip()
        if len(secret) < 32 or secret == pw:
            raise ValueError(
                "DASHBOARD_SESSION_SECRET must be >= 32 characters and distinct from admin password"
            )
        if not self.dashboard_cookie_secure:
            raise ValueError("DASHBOARD_COOKIE_SECURE must be true when APP_ENV=production")
        if not self.cors_allowed_origins or any(
            origin.strip() == "*" for origin in self.cors_allowed_origins
        ):
            raise ValueError(
                "CORS_ALLOWED_ORIGINS must specify explicit non-wildcard origins in production"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached validated application settings."""
    return Settings()
