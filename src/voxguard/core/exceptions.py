"""Application, domain, and persistence exception hierarchy."""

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
