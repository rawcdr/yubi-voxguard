"""Tests for environment configuration loading, validation, and secret safety."""

import logging

import pytest
from pydantic import ValidationError

from voxguard.core.config import Settings, get_settings
from voxguard.core.logging import SensitiveDataFilter


def test_configuration_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configuration exposes expected Phase 0 defaults when env vars are unset."""
    for env_var in (
        "APP_NAME",
        "APP_ENV",
        "DEBUG",
        "GROQ_API_KEY",
        "GROQ_LLM_MODEL",
        "GROQ_STT_MODEL",
        "AUDIO_MAX_FILE_SIZE_MB",
        "AUDIO_MAX_DURATION_SECONDS",
        "AUDIO_TEMP_DIRECTORY",
        "TRANSCRIPTION_TIMEOUT_SECONDS",
        "LLM_EVALUATION_TIMEOUT_SECONDS",
        "LLM_EVALUATION_MAX_RETRIES",
        "LLM_EVALUATION_TEMPERATURE",
        "LLM_EVALUATION_MAX_TOKENS",
        "LLM_EVALUATION_MAX_TRANSCRIPT_CHARS",
        "LLM_PROMPT_VERSION",
        "DATABASE_URL",
        "REDIS_URL",
        "LOG_LEVEL",
    ):
        monkeypatch.delenv(env_var, raising=False)

    settings = Settings(_env_file=None)

    assert settings.app_name == "VoxGuard"
    assert settings.app_env == "development"
    assert settings.debug is True
    assert settings.groq_api_key is None
    assert settings.has_groq_api_key is False
    assert settings.groq_llm_model == "openai/gpt-oss-120b"
    assert settings.groq_stt_model == "whisper-large-v3-turbo"
    assert settings.audio_max_file_size_mb == 25
    assert settings.audio_max_duration_seconds == 1800
    assert settings.audio_temp_directory is None
    assert settings.transcription_timeout_seconds == 60.0
    assert settings.llm_evaluation_timeout_seconds == 30.0
    assert settings.llm_evaluation_max_retries == 2
    assert settings.llm_evaluation_temperature == 0.0
    assert settings.llm_evaluation_max_tokens == 1200
    assert settings.llm_evaluation_max_transcript_chars == 24000
    assert settings.llm_prompt_version == "semantic-judge-v1.0"
    assert settings.database_url == "sqlite:///./voxguard.db"
    assert settings.redis_url == "redis://localhost:6379/0"
    assert settings.log_level == "INFO"


def test_missing_and_empty_optional_api_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty or omitted GROQ_API_KEY is normalized to None without error."""
    monkeypatch.setenv("GROQ_API_KEY", "   ")
    settings = Settings(_env_file=None)

    assert settings.groq_api_key is None
    assert settings.has_groq_api_key is False


def test_groq_api_key_is_masked_in_repr_and_logs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configured API keys are masked by SecretStr and redacted in log records."""
    dummy_token = "gsk_test_secret_token_123456"  # noqa: S105
    monkeypatch.setenv("GROQ_API_KEY", dummy_token)
    settings = Settings(_env_file=None)

    assert settings.has_groq_api_key is True
    assert dummy_token not in repr(settings)
    assert dummy_token not in str(settings.groq_api_key)

    log_filter = SensitiveDataFilter(secrets=(dummy_token,))
    record = logging.LogRecord(
        name="voxguard.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Using key %s",
        args=(dummy_token,),
        exc_info=None,
    )
    assert log_filter.filter(record) is True
    assert dummy_token not in record.getMessage()


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("app_env", "invalid-env"),
        ("log_level", "VERBOSE"),
        ("debug", "not-a-boolean"),
        ("app_name", "   "),
        ("database_url", ""),
    ],
)
def test_invalid_configuration_raises_validation_error(
    field_name: str,
    invalid_value: str,
) -> None:
    """Invalid settings values fail fast with Pydantic ValidationError."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field_name: invalid_value})  # type: ignore[arg-type]


def test_get_settings_cache_can_be_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    """get_settings caches configuration and reflects updates after cache_clear."""
    get_settings.cache_clear()
    monkeypatch.setenv("APP_NAME", "VoxGuard-Test")
    try:
        settings = get_settings()
        assert settings.app_name == "VoxGuard-Test"
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    "overrides",
    [
        {"debug": True},
        {"dashboard_auth_required": False},
        {"dashboard_cookie_secure": False},
        {"dashboard_admin_password": "dev-operator-pass"},
        {"dashboard_admin_password": "short"},
        {"dashboard_session_secret": "too-short-secret"},
        {"cors_allowed_origins": ["*"]},
    ],
)
def test_production_mode_rejects_unsafe_security_settings(overrides: dict[str, object]) -> None:
    """Production configuration rejects insecure defaults, weak secrets, or wildcard CORS."""
    prod_pass = "".join(["StrongOperator", "Password_2026!"])
    prod_secret = "".join(["prod-session-signing-secret-", "with-32plus-chars-0123"])
    base: dict[str, object] = {
        "_env_file": None,
        "app_env": "production",
        "debug": False,
        "dashboard_auth_required": True,
        "dashboard_admin_username": "operator",
        "dashboard_admin_password": prod_pass,
        "dashboard_session_secret": prod_secret,
        "dashboard_cookie_secure": True,
        "cors_allowed_origins": ["https://ops.voxguard.example"],
    }
    base.update(overrides)
    with pytest.raises(ValidationError):
        Settings(**base)  # type: ignore[arg-type]


def test_production_mode_accepts_complete_hardened_config() -> None:
    """Hardened production settings validate cleanly."""
    prod_pass = "".join(["StrongOperator", "Password_2026!"])
    prod_secret = "".join(["prod-session-signing-secret-", "with-32plus-chars-0123"])
    settings = Settings(
        _env_file=None,
        app_env="production",
        debug=False,
        dashboard_auth_required=True,
        dashboard_admin_username="operator",
        dashboard_admin_password=prod_pass,  # type: ignore[arg-type]
        dashboard_session_secret=prod_secret,  # type: ignore[arg-type]
        dashboard_cookie_secure=True,
        cors_allowed_origins=["https://ops.voxguard.example"],
    )
    assert settings.app_env == "production"
    assert settings.is_dashboard_auth_enforced is True
