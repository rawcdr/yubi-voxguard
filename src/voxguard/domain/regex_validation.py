"""Safe regex compilation and policy configuration validation."""

import re

from voxguard.core.exceptions import DomainValidationError

_MAX_REGEX_LENGTH = 512
# Detects unbounded quantifiers (+, *, {m,}) nested inside another unbounded quantifier.
_NESTED_QUANTIFIER_RE = re.compile(r"\([^()]*?(?:[+*]|\{\d+,\})[^()]*?\)\s*(?:[+*]|\{\d+,\})")
_BACKREFERENCE_RE = re.compile(r"\\[1-9]|(?:\(\?P=)")


def validate_safe_regex(pattern: str, *, case_sensitive: bool = False) -> re.Pattern[str]:
    """Compile a regex pattern after rejecting unsafe or ReDoS-prone constructs."""
    if not pattern or not pattern.strip():
        raise DomainValidationError("Regex pattern must not be empty")
    if len(pattern) > _MAX_REGEX_LENGTH:
        raise DomainValidationError(
            f"Regex pattern exceeds maximum length of {_MAX_REGEX_LENGTH} characters"
        )
    if _NESTED_QUANTIFIER_RE.search(pattern):
        raise DomainValidationError(
            "Unsafe regex rejected: nested quantifiers may cause catastrophic backtracking",
            details={"pattern": pattern},
        )
    if _BACKREFERENCE_RE.search(pattern):
        raise DomainValidationError(
            "Unsafe regex rejected: backreferences are not permitted",
            details={"pattern": pattern},
        )

    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        return re.compile(pattern, flags)
    except re.error as exc:
        raise DomainValidationError(
            f"Invalid regex pattern: {exc}",
            details={"pattern": pattern},
        ) from exc
