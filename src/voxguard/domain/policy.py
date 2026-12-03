"""Domain entities for deterministic policy rules, violations, and evaluations."""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from voxguard.core.exceptions import DomainValidationError
from voxguard.domain.enums import PolicyCategory, RuleType, Severity, SpeakerRole
from voxguard.domain.models import ensure_utc, utc_now
from voxguard.domain.regex_validation import validate_safe_regex

ENGINE_VERSION = "phase4-hybrid-v1"


@dataclass(frozen=True, slots=True)
class MultiTurnStep:
    """Single step in a deterministic multi-turn conversation rule."""

    speaker: SpeakerRole | None = None
    patterns: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    must_not_contain: tuple[str, ...] = ()
    max_turn_gap: int = 3

    def __post_init__(self) -> None:
        if self.speaker is not None and not isinstance(self.speaker, SpeakerRole):
            object.__setattr__(self, "speaker", SpeakerRole(self.speaker))
        if self.max_turn_gap < 1 or self.max_turn_gap > 20:
            raise DomainValidationError("MultiTurnStep max_turn_gap must be between 1 and 20")
        if not self.patterns and not self.keywords and not self.must_not_contain:
            raise DomainValidationError(
                "MultiTurnStep must define patterns, keywords, or must_not_contain"
            )
        for pat in self.patterns:
            validate_safe_regex(pat)

    def to_dict(self) -> dict[str, Any]:
        """Serialize step to JSON-compatible dictionary."""
        return {
            "speaker": self.speaker.value if self.speaker is not None else None,
            "patterns": list(self.patterns),
            "keywords": list(self.keywords),
            "must_not_contain": list(self.must_not_contain),
            "max_turn_gap": self.max_turn_gap,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "MultiTurnStep":
        """Deserialize and validate MultiTurnStep from configuration dict."""
        speaker_raw = raw.get("speaker")
        return cls(
            speaker=SpeakerRole(speaker_raw) if speaker_raw else None,
            patterns=tuple(str(p) for p in raw.get("patterns", ())),
            keywords=tuple(str(k) for k in raw.get("keywords", ())),
            must_not_contain=tuple(str(k) for k in raw.get("must_not_contain", ())),
            max_turn_gap=int(raw.get("max_turn_gap", 3)),
        )


@dataclass(frozen=True, slots=True)
class RuleConfig:
    """Validated declarative configuration for a deterministic safety rule."""

    rule_id: str
    rule_type: RuleType
    description: str
    enabled: bool = True
    scope: Literal["turn", "conversation"] = "turn"
    speakers: tuple[SpeakerRole, ...] = ()
    case_sensitive: bool = False
    patterns: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    context_keywords: tuple[str, ...] = ()
    excluded_context_keywords: tuple[str, ...] = ()
    steps: tuple[MultiTurnStep, ...] = ()

    def __post_init__(self) -> None:
        if not self.rule_id.strip():
            raise DomainValidationError("RuleConfig rule_id must not be empty")
        if not self.description.strip():
            raise DomainValidationError("RuleConfig description must not be empty")
        if not isinstance(self.rule_type, RuleType):
            object.__setattr__(self, "rule_type", RuleType(self.rule_type))
        normalized_speakers = tuple(
            sp if isinstance(sp, SpeakerRole) else SpeakerRole(sp) for sp in self.speakers
        )
        object.__setattr__(self, "speakers", normalized_speakers)

        if self.rule_type == RuleType.EXACT_MATCH and not self.patterns:
            raise DomainValidationError(f"Rule {self.rule_id} exact_match requires patterns")
        if self.rule_type == RuleType.REGEX:
            if not self.patterns:
                raise DomainValidationError(f"Rule {self.rule_id} regex requires patterns")
            for pat in self.patterns:
                validate_safe_regex(pat, case_sensitive=self.case_sensitive)
        if self.rule_type == RuleType.KEYWORD_CONTEXT and not self.keywords:
            raise DomainValidationError(f"Rule {self.rule_id} keyword_context requires keywords")
        if self.rule_type == RuleType.SPEAKER_AWARE:
            if not self.speakers:
                raise DomainValidationError(f"Rule {self.rule_id} speaker_aware requires speakers")
            if not (self.patterns or self.keywords):
                raise DomainValidationError(
                    f"Rule {self.rule_id} speaker_aware requires patterns or keywords"
                )
            for pat in self.patterns:
                validate_safe_regex(pat, case_sensitive=self.case_sensitive)
        if self.rule_type == RuleType.MULTI_TURN:
            if self.scope != "conversation":
                raise DomainValidationError(
                    f"Rule {self.rule_id} multi_turn must use scope='conversation'"
                )
            if len(self.steps) < 2:
                raise DomainValidationError(
                    f"Rule {self.rule_id} multi_turn requires at least 2 steps"
                )

    def to_dict(self) -> dict[str, Any]:
        """Serialize RuleConfig to JSON-compatible dictionary."""
        return {
            "rule_id": self.rule_id,
            "rule_type": self.rule_type.value,
            "description": self.description,
            "enabled": self.enabled,
            "scope": self.scope,
            "speakers": [s.value for s in self.speakers],
            "case_sensitive": self.case_sensitive,
            "patterns": list(self.patterns),
            "keywords": list(self.keywords),
            "context_keywords": list(self.context_keywords),
            "excluded_context_keywords": list(self.excluded_context_keywords),
            "steps": [step.to_dict() for step in self.steps],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "RuleConfig":
        """Deserialize and validate RuleConfig from dictionary."""
        return cls(
            rule_id=str(raw["rule_id"]),
            rule_type=RuleType(raw["rule_type"]),
            description=str(raw.get("description", "")),
            enabled=bool(raw.get("enabled", True)),
            scope=raw.get("scope", "turn"),
            speakers=tuple(SpeakerRole(s) for s in raw.get("speakers", ())),
            case_sensitive=bool(raw.get("case_sensitive", False)),
            patterns=tuple(str(p) for p in raw.get("patterns", ())),
            keywords=tuple(str(k) for k in raw.get("keywords", ())),
            context_keywords=tuple(str(k) for k in raw.get("context_keywords", ())),
            excluded_context_keywords=tuple(
                str(k) for k in raw.get("excluded_context_keywords", ())
            ),
            steps=tuple(MultiTurnStep.from_dict(st) for st in raw.get("steps", ())),
        )


def compute_violation_fingerprint(
    *,
    call_id: UUID,
    policy_id: UUID,
    policy_version: int,
    rule_id: str,
    turn_id: UUID | None,
    char_start: int | None,
    char_end: int | None,
    evidence: str,
    source: str = "deterministic",
) -> str:
    """Compute a deterministic SHA-256 fingerprint for a policy violation finding."""
    payload = {
        "call_id": str(call_id),
        "policy_id": str(policy_id),
        "policy_version": policy_version,
        "rule_id": rule_id,
        "source": source,
        "turn_id": str(turn_id) if turn_id is not None else None,
        "char_start": char_start,
        "char_end": char_end,
        "evidence": evidence,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class PolicyDefinition:
    """Versioned configurable policy definition stored in the PolicyRegistry."""

    name: str
    description: str
    category: PolicyCategory
    severity: Severity
    rules: tuple[RuleConfig, ...]
    id: UUID = field(default_factory=uuid4)
    enabled: bool = True
    version: int = 1
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise DomainValidationError("Policy name must not be empty")
        if not self.description.strip():
            raise DomainValidationError("Policy description must not be empty")
        if self.version < 1:
            raise DomainValidationError("Policy version must be >= 1")
        if not isinstance(self.category, PolicyCategory):
            object.__setattr__(self, "category", PolicyCategory(self.category))
        if not isinstance(self.severity, Severity):
            object.__setattr__(self, "severity", Severity(self.severity))
        if not self.rules:
            raise DomainValidationError("Policy must contain at least one rule configuration")
        seen_rule_ids: set[str] = set()
        for rule in self.rules:
            if rule.rule_id in seen_rule_ids:
                raise DomainValidationError(
                    f"Duplicate rule_id '{rule.rule_id}' in policy '{self.name}'"
                )
            seen_rule_ids.add(rule.rule_id)
        object.__setattr__(self, "created_at", ensure_utc(self.created_at, "policy.created_at"))
        object.__setattr__(self, "updated_at", ensure_utc(self.updated_at, "policy.updated_at"))
