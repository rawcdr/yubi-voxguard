"""Strict Pydantic schemas and validated structures for LLM-as-a-Judge output."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from voxguard.domain.enums import Severity


class LLMSemanticFindingRaw(BaseModel):
    """Strict structured finding schema expected from the LLM semantic judge."""

    model_config = ConfigDict(extra="forbid")

    policy_id: UUID
    policy_version: int = Field(..., ge=1)
    severity: Severity
    rule_id: str = Field(..., min_length=1, max_length=128)
    turn_id: UUID
    evidence: str = Field(..., min_length=1)
    char_start: int = Field(..., ge=0)
    char_end: int = Field(..., gt=0)
    reasoning_summary: str = Field(..., min_length=1, max_length=300)
    confidence: float = Field(..., ge=0.0, le=1.0)
    recommended_action: str = Field(..., min_length=1, max_length=200)


class LLMJudgeResponseRaw(BaseModel):
    """Top-level JSON schema returned by the LLM semantic judge."""

    model_config = ConfigDict(extra="forbid")

    findings: list[LLMSemanticFindingRaw] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ValidatedSemanticFinding:
    """Verified semantic finding with exact transcript span and registered policy."""

    policy_id: UUID
    policy_version: int
    severity: Severity
    rule_id: str
    turn_id: UUID
    evidence: str
    char_start: int
    char_end: int
    reasoning_summary: str
    confidence: float
    recommended_action: str


@dataclass(frozen=True, slots=True)
class LLMJudgeRawResult:
    """Raw structured response returned by an LLMJudgeProvider."""

    provider_name: str
    model_name: str
    prompt_version: str
    parsed: LLMJudgeResponseRaw
