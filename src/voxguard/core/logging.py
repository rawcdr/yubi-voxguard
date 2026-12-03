"""Centralized logging configuration with secret redaction."""

import logging
import re
import sys

_GROQ_KEY_PATTERN = re.compile(r"gsk_[A-Za-z0-9]{10,}")


class SensitiveDataFilter(logging.Filter):
    """Logging filter that redacts API keys and configured secrets."""

    def __init__(self, secrets: tuple[str, ...] = ()) -> None:
        super().__init__()
        self._secrets = tuple(s for s in secrets if s)

    def _redact(self, text: str) -> str:
        redacted = _GROQ_KEY_PATTERN.sub("[REDACTED_GROQ_KEY]", text)
        for secret in self._secrets:
            if secret in redacted:
                redacted = redacted.replace(secret, "[REDACTED]")
        return redacted

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact sensitive values from log message and arguments."""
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
        return True


def configure_logging(log_level: str = "INFO", secrets: tuple[str, ...] = ()) -> None:
    """Configure root logging with consistent formatting and secret redaction."""
    numeric_level = getattr(logging, log_level.upper(), logging.INFO)

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(numeric_level)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
    )
    handler.addFilter(SensitiveDataFilter(secrets=secrets))

    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)
    root_logger.handlers.clear()
    root_logger.addHandler(handler)

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(logger_name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True
