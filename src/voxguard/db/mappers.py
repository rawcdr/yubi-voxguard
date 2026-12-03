"""Explicit mappers between SQLAlchemy ORM rows and pure domain entities."""

from collections.abc import Sequence

from voxguard.db.models import (
    AuditJobORM,
    CallORM,
    ConversationTurnORM,
    EvaluationResultORM,
    PolicyORM,
    TranscriptionRecordORM,
    ViolationORM,
)
from voxguard.domain.enums import (
    AuditJobStatus,
    CallStatus,
    EvaluationMode,
    EvaluationStatus,
    FindingSource,
    PolicyCategory,
    SemanticEvaluationStatus,
    Severity,
    SpeakerRole,
)
from voxguard.domain.models import (
    AuditJob,
    Call,
    Conversation,
    ConversationTurn,
    EvaluationResult,
    Violation,
)
from voxguard.domain.policy import PolicyDefinition, RuleConfig
from voxguard.domain.transcription import (
    TranscriptionMetadata,
    TranscriptionResult,
    TranscriptSegment,
)


def turn_orm_to_domain(row: ConversationTurnORM) -> ConversationTurn:
    """Map ConversationTurnORM to immutable domain ConversationTurn."""
    return ConversationTurn(
        id=row.id,
        call_id=row.call_id,
        sequence_number=row.sequence_number,
        speaker=SpeakerRole(row.speaker),
        content=row.content,
        timestamp=row.timestamp,
        start_seconds=row.start_seconds,
        end_seconds=row.end_seconds,
        speaker_label=row.speaker_label,
        confidence=row.confidence,
    )


def call_orm_to_domain(row: CallORM, *, include_turns: bool = False) -> Call:
    """Map CallORM to domain Call aggregate without leaking ORM state."""
    conversation: Conversation | None = None
    if include_turns and row.conversation is not None:
        turns = tuple(turn_orm_to_domain(turn) for turn in row.turns)
        conversation = Conversation(
            id=row.conversation.id,
            call_id=row.id,
            turns=turns,
            created_at=row.conversation.created_at,
        )

    return Call(
        id=row.id,
        external_call_id=row.external_call_id,
        status=CallStatus(row.status),
        started_at=row.started_at,
        ended_at=row.ended_at,
        metadata=dict(row.call_metadata),
        conversation=conversation,
        idempotency_hash=row.idempotency_hash,
        turn_count=row.turn_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def audit_job_orm_to_domain(row: AuditJobORM) -> AuditJob:
    """Map AuditJobORM to domain AuditJob."""
    return AuditJob(
        id=row.id,
        call_id=row.call_id,
        status=AuditJobStatus(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        error=row.error,
    )


def transcription_orm_to_domain(
    record: TranscriptionRecordORM,
    turns: Sequence[ConversationTurnORM],
) -> TranscriptionResult:
    """Reconstruct normalized TranscriptionResult from persisted record and turns."""
    segments = tuple(
        TranscriptSegment(
            sequence_number=turn.sequence_number,
            start_seconds=turn.start_seconds if turn.start_seconds is not None else 0.0,
            end_seconds=(
                turn.end_seconds
                if turn.end_seconds is not None
                else (turn.start_seconds if turn.start_seconds is not None else 0.0)
            ),
            text=turn.content,
            speaker=SpeakerRole(turn.speaker),
            speaker_label=turn.speaker_label,
            confidence=turn.confidence,
        )
        for turn in sorted(turns, key=lambda item: item.sequence_number)
    )
    metadata = TranscriptionMetadata(
        provider=record.provider,
        model=record.model,
        language=record.language,
        duration_seconds=record.duration_seconds,
        source_format=record.source_format,
        sample_rate_hz=record.sample_rate_hz,
        channels=record.channels,
        diarized=record.diarized,
        segment_count=record.segment_count,
    )
    return TranscriptionResult(
        id=record.id,
        call_id=record.call_id,
        text=record.raw_text,
        segments=segments,
        metadata=metadata,
        audio_sha256=record.audio_sha256,
        created_at=record.created_at,
    )


def policy_orm_to_domain(row: PolicyORM) -> PolicyDefinition:
    """Map PolicyORM to validated PolicyDefinition."""
    rules = tuple(RuleConfig.from_dict(item) for item in row.rule_config)
    return PolicyDefinition(
        id=row.id,
        name=row.name,
        description=row.description,
        category=PolicyCategory(row.category),
        severity=Severity(row.severity),
        enabled=row.enabled,
        version=row.version,
        rules=rules,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def violation_orm_to_domain(row: ViolationORM) -> Violation:
    """Map ViolationORM to domain Violation."""
    return Violation(
        id=row.id,
        call_id=row.call_id,
        evaluation_id=row.evaluation_id,
        policy_id=row.policy_id,
        policy_version=row.policy_version,
        rule_id=row.rule_id,
        source=FindingSource(row.source),
        turn_id=row.turn_id,
        char_start=row.char_start,
        char_end=row.char_end,
        severity=Severity(row.severity),
        evidence=row.evidence,
        reasoning_summary=row.reasoning_summary,
        confidence=row.confidence,
        recommended_action=row.recommended_action,
        fingerprint=row.fingerprint,
        timestamp=row.timestamp,
    )


def evaluation_orm_to_domain(row: EvaluationResultORM) -> EvaluationResult:
    """Map EvaluationResultORM to domain EvaluationResult."""
    return EvaluationResult(
        id=row.id,
        call_id=row.call_id,
        status=EvaluationStatus(row.status),
        score=row.score,
        confidence=row.confidence,
        engine_version=row.engine_version,
        policy_pack_version=row.policy_pack_version,
        evaluated_policy_count=row.evaluated_policy_count,
        violation_count=row.violation_count,
        evaluation_mode=EvaluationMode(row.evaluation_mode),
        deterministic_status=EvaluationStatus(row.deterministic_status),
        semantic_status=SemanticEvaluationStatus(row.semantic_status),
        deterministic_violation_count=row.deterministic_violation_count,
        semantic_violation_count=row.semantic_violation_count,
        llm_provider=row.llm_provider,
        llm_model=row.llm_model,
        prompt_version=row.prompt_version,
        semantic_error_category=row.semantic_error_category,
        idempotency_key=row.idempotency_key,
        error=row.error,
        created_at=row.created_at,
    )
