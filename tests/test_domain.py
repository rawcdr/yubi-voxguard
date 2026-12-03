"""Unit tests for pure domain models, enums, invariants, and state transitions."""

from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from voxguard.core.exceptions import DomainValidationError, InvalidStateTransitionError
from voxguard.domain import (
    AuditJob,
    AuditJobStatus,
    Call,
    CallStatus,
    Conversation,
    ConversationTurn,
    EvaluationResult,
    EvaluationStatus,
    Policy,
    Severity,
    SpeakerRole,
    Violation,
)


def test_call_and_conversation_preserve_verbatim_transcript_and_utc() -> None:
    """Domain entities normalize non-UTC timestamps to UTC and preserve transcript verbatim."""
    call_id = uuid4()
    ist = timezone(timedelta(hours=5, minutes=30))
    t0 = datetime(2026, 12, 3, 14, 0, 0, tzinfo=ist)
    t1 = datetime(2026, 12, 3, 14, 0, 5, tzinfo=ist)
    verbatim_text = "  Hello! Your OTP is [MASKED] — please confirm.  \n"

    turns = (
        ConversationTurn(
            id=uuid4(),
            call_id=call_id,
            sequence_number=1,
            speaker=SpeakerRole.AGENT,
            content=verbatim_text,
            timestamp=t0,
        ),
        ConversationTurn(
            id=uuid4(),
            call_id=call_id,
            sequence_number=2,
            speaker=SpeakerRole.CUSTOMER,
            content="Confirmed.",
            timestamp=t1,
        ),
    )
    conversation = Conversation(id=uuid4(), call_id=call_id, turns=turns, created_at=t0)
    call = Call(
        id=call_id,
        external_call_id="ext-domain-001",
        status=CallStatus.INGESTED,
        started_at=t0,
        ended_at=t1,
        metadata={"region": "in"},
        conversation=conversation,
        created_at=t0,
        updated_at=t1,
    )

    assert call.started_at.tzinfo == UTC
    assert call.started_at.hour == 8
    assert call.started_at.minute == 30
    assert call.turn_count == 2
    assert conversation.turns[0].content == verbatim_text


def test_naive_timestamp_is_rejected_in_domain() -> None:
    """Naive datetimes without timezone info raise DomainValidationError."""
    with pytest.raises(DomainValidationError, match="timezone"):
        Call(
            external_call_id="ext-naive",
            started_at=datetime(2026, 12, 3, 10, 0, 0),
        )


def test_call_ended_before_started_is_rejected() -> None:
    """Call with ended_at < started_at raises DomainValidationError."""
    start = datetime(2026, 12, 3, 10, 0, 10, tzinfo=UTC)
    end = datetime(2026, 12, 3, 10, 0, 5, tzinfo=UTC)
    with pytest.raises(DomainValidationError, match="ended_at"):
        Call(external_call_id="ext-bad-window", started_at=start, ended_at=end)


def test_conversation_rejects_mismatched_call_id() -> None:
    """Turns belonging to a different call_id cannot be attached to Conversation."""
    call_id = uuid4()
    other_call_id = uuid4()
    now = datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC)
    turn = ConversationTurn(
        id=uuid4(),
        call_id=other_call_id,
        sequence_number=1,
        speaker=SpeakerRole.AGENT,
        content="Hello",
        timestamp=now,
    )
    with pytest.raises(DomainValidationError, match="parent call"):
        Conversation(id=uuid4(), call_id=call_id, turns=(turn,), created_at=now)


@pytest.mark.parametrize("sequences", [(2, 1), (1, 3), (1, 1), (2, 3)])
def test_conversation_rejects_invalid_or_duplicate_sequence_numbers(
    sequences: tuple[int, int],
) -> None:
    """Non-consecutive, out-of-order, or duplicate sequence numbers fail domain invariants."""
    call_id = uuid4()
    t0 = datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC)
    turns = tuple(
        ConversationTurn(
            id=uuid4(),
            call_id=call_id,
            sequence_number=seq,
            speaker=SpeakerRole.AGENT,
            content=f"Turn {idx}",
            timestamp=t0 + timedelta(seconds=idx),
        )
        for idx, seq in enumerate(sequences)
    )
    with pytest.raises(DomainValidationError):
        Conversation(id=uuid4(), call_id=call_id, turns=turns, created_at=t0)


def test_conversation_rejects_negative_sequence_and_decreasing_timestamps() -> None:
    """Negative sequence numbers and backwards turn timestamps fail domain validation."""
    call_id = uuid4()
    t0 = datetime(2026, 12, 3, 10, 0, 10, tzinfo=UTC)
    with pytest.raises(DomainValidationError, match="non-negative"):
        ConversationTurn(
            id=uuid4(),
            call_id=call_id,
            sequence_number=-1,
            speaker=SpeakerRole.CUSTOMER,
            content="Invalid seq",
            timestamp=t0,
        )

    turn1 = ConversationTurn(
        id=uuid4(),
        call_id=call_id,
        sequence_number=1,
        speaker=SpeakerRole.AGENT,
        content="First",
        timestamp=t0,
    )
    turn2 = ConversationTurn(
        id=uuid4(),
        call_id=call_id,
        sequence_number=2,
        speaker=SpeakerRole.CUSTOMER,
        content="Earlier timestamp",
        timestamp=t0 - timedelta(seconds=5),
    )
    with pytest.raises(DomainValidationError, match="timestamps"):
        Conversation(id=uuid4(), call_id=call_id, turns=(turn1, turn2), created_at=t0)


def test_audit_job_valid_and_invalid_transitions() -> None:
    """AuditJob enforces the explicit lifecycle transition state machine."""
    call_id = uuid4()
    t0 = datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC)
    job = AuditJob(call_id=call_id, created_at=t0, updated_at=t0)
    assert job.status == AuditJobStatus.PENDING

    in_progress = job.transition_to(AuditJobStatus.IN_PROGRESS, at=t0 + timedelta(seconds=1))
    assert in_progress.status == AuditJobStatus.IN_PROGRESS

    completed = in_progress.transition_to(AuditJobStatus.COMPLETED, at=t0 + timedelta(seconds=2))
    assert completed.status == AuditJobStatus.COMPLETED
    assert completed.error is None

    # Terminal COMPLETED cannot transition anywhere.
    with pytest.raises(InvalidStateTransitionError):
        completed.transition_to(AuditJobStatus.IN_PROGRESS)

    # PENDING cannot jump directly to COMPLETED.
    with pytest.raises(InvalidStateTransitionError):
        job.transition_to(AuditJobStatus.COMPLETED)

    # FAILED can transition back to PENDING for retry, clearing prior error.
    failed = in_progress.transition_to(AuditJobStatus.FAILED, error="transient error")
    assert failed.error == "transient error"
    retried = failed.transition_to(AuditJobStatus.PENDING)
    assert retried.status == AuditJobStatus.PENDING
    assert retried.error is None


def test_policy_violation_and_evaluation_result_domain_invariants() -> None:
    """Policy, Violation, and EvaluationResult validate bounds and required text."""
    now = datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC)
    policy = Policy(
        name="no_pii_disclosure",
        description="Agent must not disclose full card numbers.",
        severity=Severity.CRITICAL,
        created_at=now,
        updated_at=now,
    )
    violation = Violation(
        call_id=uuid4(),
        policy_id=policy.id,
        severity=Severity.CRITICAL,
        evidence="Turn 3 disclosed PAN digits.",
        timestamp=now,
    )
    result = EvaluationResult(
        call_id=violation.call_id,
        status=EvaluationStatus.VIOLATION,
        score=0.2,
        confidence=0.95,
        created_at=now,
    )
    assert result.score == 0.2

    with pytest.raises(DomainValidationError, match="score"):
        EvaluationResult(
            call_id=violation.call_id,
            status=EvaluationStatus.PASSED,
            score=1.5,
            confidence=0.9,
            created_at=now,
        )
