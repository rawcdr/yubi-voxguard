"""Re-export safe regex validation from the pure domain layer."""

from voxguard.domain.regex_validation import validate_safe_regex

__all__ = ["validate_safe_regex"]
