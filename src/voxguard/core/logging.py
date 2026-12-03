"""Centralized structured logging with correlation IDs and secret redaction."""

import json
import logging
import re
import sys
from contextvars import ContextVar, Token
from datetime import UTC, datetime

_GROQ_KEY_PATTERN = re.compile(r"gsk_[A-Za-z0-9]{10,}")
_URL_CREDENTIAL_PATTERN = re.compile(r"(://[^:\s/@]+:)([^@\s]+)(@)")
_STANDARD_LOG_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys()) | {
    "correlation_id",
    "message",
    "asctime",
}

correlation_id_ctx: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def get_correlation_id() -> str | None:
    """Return the active request/task correlation ID, if any."""
    return correlation_id_ctx.get()


def set_correlation_id(correlation_id: str) -> Token[str | None]:
    """Bind a correlation ID to the current execution context."""
    return correlation_id_ctx.set(correlation_id)


def reset_correlation_id(token: Token[str | None]) -> None:
    """Restore the previous correlation ID context."""
    correlation_id_ctx.reset(token)


class CorrelationIdFilter(logging.Filter):
    """Injects the current correlation_id into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Attach correlation_id attribute to log record."""
        record.correlation_id = correlation_id_ctx.get() or "-"
        return True


class SensitiveDataFilter(logging.Filter):
    """Logging filter that redacts API keys and configured secrets."""

    def __init__(self, secrets: tuple[str, ...] = ()) -> None:
        super().__init__()
        self._secrets = tuple(s for s in secrets if s)

    def _redact(self, text: str) -> str:
        redacted = _GROQ_KEY_PATTERN.sub("[REDACTED_GROQ_KEY]", text)
        redacted = _URL_CREDENTIAL_PATTERN.sub(r"\1[REDACTED]\3", redacted)
        for secret in self._secrets:
            if secret in redacted:
                redacted = redacted.replace(secret, "[REDACTED]")
        return redacted

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact sensitive values from log message, arguments, and extra fields."""
        record.msg = self._redact(str(record.msg))
        if isinstance(record.args, tuple):
            record.args = tuple(
                self._redact(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        elif isinstance(record.args, dict):
            record.args = {
                key: self._redact(val) if isinstance(val, str) else val
                for key, val in record.args.items()
            }
        for key, value in list(record.__dict__.items()):
            if key not in _STANDARD_LOG_ATTRS and isinstance(value, str):
                record.__dict__[key] = self._redact(value)
        return True


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON with structured context."""

    def format(self, record: logging.LogRecord) -> str:
        """Serialize log record to structured JSON."""
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "correlation_id": getattr(record, "correlation_id", "-"),
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(log_level: str = "INFO", secrets: tuple[str, ...] = ()) -> None:
    """Configure root logging with structured JSON output and secret redaction."""
    numeric_level = getattr(logging, log_level.upper(), logging.INFO)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(numeric_level)
    handler.setFormatter(StructuredJsonFormatter())
    handler.addFilter(CorrelationIdFilter())
    handler.addFilter(SensitiveDataFilter(secrets=secrets))

    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)
    root_logger.handlers.clear()
    root_logger.addHandler(handler)

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(logger_name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True
