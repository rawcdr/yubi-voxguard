"""Application, domain, audio, transcription, and persistence exception hierarchy."""

from typing import Any


class VoxGuardError(Exception):
    """Base exception for all VoxGuard application errors."""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class DomainValidationError(VoxGuardError):
    """Raised when domain invariants or business rules are violated."""


class ConflictError(VoxGuardError):
    """Raised when an operation conflicts with existing persisted state."""


class EntityNotFoundError(VoxGuardError):
    """Raised when a requested domain entity cannot be found."""


class InvalidStateTransitionError(VoxGuardError):
    """Raised when an entity state transition violates allowed lifecycle rules."""


class DatabaseOperationError(VoxGuardError):
    """Raised when a database transaction fails unexpectedly."""


class UnsupportedMediaError(VoxGuardError):
    """Raised when an uploaded audio format or codec is unsupported."""


class PayloadTooLargeError(VoxGuardError):
    """Raised when an uploaded audio payload exceeds configured byte limits."""


class AudioProcessingError(VoxGuardError):
    """Raised when audio validation, decoding, or normalization fails."""


class TranscriptionProviderError(VoxGuardError):
    """Raised when the external speech-to-text provider fails or returns invalid data."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "upstream_error",
        status_code: int = 502,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details=details)
        self.error_code = error_code
        self.status_code = status_code


class SemanticEvaluationError(VoxGuardError):
    """Raised when LLM semantic evaluation fails or returns invalid structured output."""

    def __init__(
        self,
        message: str,
        *,
        error_category: str = "upstream_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details=details)
        self.error_category = error_category
