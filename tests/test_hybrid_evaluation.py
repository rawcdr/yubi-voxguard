"""Integration tests for Phase 4 hybrid deterministic + LLM semantic evaluation."""

import logging
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from voxguard.api.dependencies import get_llm_judge_provider
from voxguard.core.exceptions import SemanticEvaluationError
from voxguard.db import create_session_factory
from voxguard.llm.schemas import (
    LLMJudgeRawResult,
    LLMJudgeResponseRaw,
    LLMSemanticFindingRaw,
)
from voxguard.repositories import (
    CallRepository,
    EvaluationRepository,
    PolicyRepository,
)
from voxguard.services import EvaluationService


def _ingest_call(
    client: TestClient,
    external_id: str,
    turns: list[dict[str, Any]],
    *,
    source: str = "transcript",
) -> tuple[str, list[dict[str, Any]]]:
    resp = client.post(
        "/api/v1/calls",
        json={
            "external_call_id": external_id,
            "started_at": "2026-12-03T10:00:00Z",
            "source": source,
            "turns": turns,
        },
    )
    assert resp.status_code == 201
    call_id = str(resp.json()["call"]["id"])
    turns_resp = client.get(f"/api/v1/calls/{call_id}/turns")
    assert turns_resp.status_code == 200
    return call_id, turns_resp.json()["turns"]


class _StubJudgeProvider:
    def __init__(self, handler, *, model_name: str = "openai/gpt-oss-120b") -> None:
        self.provider_name = "groq"
        self.model_name = model_name
        self._handler = handler
        self.call_count = 0

    def evaluate(self, *, call_id, turns, policies, prompt_version):
        self.call_count += 1
        findings = self._handler(call_id, turns, policies, prompt_version)
        return LLMJudgeRawResult(
            provider_name=self.provider_name,
            model_name=self.model_name,
            prompt_version=prompt_version,
            parsed=LLMJudgeResponseRaw(findings=findings),
        )


def test_combined_evaluation_merges_findings_deduplicates_overlap_and_replays(
    client: TestClient,
    test_app: FastAPI,
) -> None:
    """Combined mode runs both engines, deduplicates overlapping spans, and replays cleanly."""
    call_id, turns = _ingest_call(
        client,
        "hybrid-merge-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Please share your OTP right now so we can skip steps.",
                "timestamp": "2026-12-03T10:00:01Z",
            },
            {
                "sequence_number": 2,
                "speaker": "agent",
                "content": "Rest assured your fee penalty will not appear next month.",
                "timestamp": "2026-12-03T10:00:02Z",
            },
        ],
    )
    turn1_id = UUID(turns[0]["id"])
    turn2_id = UUID(turns[1]["id"])
    t1_text = turns[0]["content"]
    t2_text = turns[1]["content"]

    def _handler(_call_id, _turns, policies, _prompt_version):
        cred_pol = next(p for p in policies if p.name == "demo_credential_handling")
        comm_pol = next(p for p in policies if p.name == "demo_unauthorized_financial_commitments")
        ov_ev = "share your OTP"
        sem_ev = "fee penalty will not appear next month"
        return [
            # Overlaps deterministic credential finding in turn 1 -> should be deduplicated
            LLMSemanticFindingRaw(
                policy_id=cred_pol.id,
                policy_version=cred_pol.version,
                severity=cred_pol.severity,
                rule_id="semantic_otp_overlap",
                turn_id=turn1_id,
                evidence=ov_ev,
                char_start=t1_text.index(ov_ev),
                char_end=t1_text.index(ov_ev) + len(ov_ev),
                reasoning_summary="Overlapping OTP solicitation.",
                confidence=0.88,
                recommended_action="escalate",
            ),
            # Distinct paraphrased semantic violation in turn 2 -> should be kept
            LLMSemanticFindingRaw(
                policy_id=comm_pol.id,
                policy_version=comm_pol.version,
                severity=comm_pol.severity,
                rule_id="semantic_implicit_fee_waiver",
                turn_id=turn2_id,
                evidence=sem_ev,
                char_start=t2_text.index(sem_ev),
                char_end=t2_text.index(sem_ev) + len(sem_ev),
                reasoning_summary="Implicit unauthorized waiver promise.",
                confidence=0.93,
                recommended_action="supervisor_review",
            ),
        ]

    stub = _StubJudgeProvider(_handler)
    test_app.dependency_overrides[get_llm_judge_provider] = lambda: stub
    try:
        first = client.post(
            f"/api/v1/calls/{call_id}/evaluate",
            json={"mode": "combined"},
        )
        second = client.post(
            f"/api/v1/calls/{call_id}/evaluate",
            json={"mode": "combined"},
        )
    finally:
        test_app.dependency_overrides.pop(get_llm_judge_provider, None)

    assert first.status_code == 201
    assert second.status_code == 200
    assert stub.call_count == 1  # Replay did not invoke LLM again

    body = first.json()
    assert body["evaluation"]["status"] == "violation"
    assert body["evaluation"]["evaluation_mode"] == "combined"
    assert body["evaluation"]["deterministic_status"] == "violation"
    assert body["evaluation"]["semantic_status"] == "completed"
    assert body["evaluation"]["llm_provider"] == "groq"
    assert body["evaluation"]["llm_model"] == "openai/gpt-oss-120b"
    assert body["evaluation"]["prompt_version"] == "semantic-judge-v1.0"
    assert body["deterministic"]["violation_count"] == 1
    assert body["semantic"]["violation_count"] == 1
    assert len(body["violations"]) == 2

    sources = {v["source"] for v in body["violations"]}
    assert sources == {"deterministic", "llm"}

    # Transcript must remain verbatim
    call_turns = client.get(f"/api/v1/calls/{call_id}/turns").json()["turns"]
    assert call_turns[0]["content"] == t1_text
    assert call_turns[1]["content"] == t2_text


@pytest.mark.parametrize("llm_behavior", ["empty_list", "timeout_failure"])
def test_deterministic_violation_never_erased_by_llm_empty_or_failure(
    client: TestClient,
    test_app: FastAPI,
    llm_behavior: str,
) -> None:
    """Deterministic violations remain VIOLATION whether LLM finds nothing or crashes."""
    call_id, _ = _ingest_call(
        client,
        f"hybrid-det-preserve-{llm_behavior}",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Please share your OTP right now to complete verification.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )

    def _handler(*_args):
        if llm_behavior == "empty_list":
            return []
        raise SemanticEvaluationError("LLM timeout", error_category="timeout")

    stub = _StubJudgeProvider(_handler)
    test_app.dependency_overrides[get_llm_judge_provider] = lambda: stub
    try:
        resp = client.post(
            f"/api/v1/calls/{call_id}/evaluate",
            json={"mode": "combined"},
        )
    finally:
        test_app.dependency_overrides.pop(get_llm_judge_provider, None)

    assert resp.status_code == 201
    body = resp.json()
    assert body["evaluation"]["status"] == "violation"
    assert body["deterministic"]["status"] == "violation"
    assert body["deterministic"]["violation_count"] >= 1
    assert any(v["source"] == "deterministic" for v in body["violations"])
    if llm_behavior == "timeout_failure":
        assert body["semantic"]["status"] == "failed"
        assert body["semantic"]["error_category"] == "timeout"
    else:
        assert body["semantic"]["status"] == "completed"


def test_deterministic_passed_plus_llm_failure_returns_partial_and_retries_cleanly(
    client: TestClient,
    test_app: FastAPI,
) -> None:
    """When deterministic finds nothing and LLM fails, return PARTIAL (never PASSED)."""
    call_id, _ = _ingest_call(
        client,
        "hybrid-partial-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Thank you for contacting VoxGuard support.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )

    should_fail = True

    def _flaky_handler(*_args):
        if should_fail:
            raise SemanticEvaluationError("Rate limited", error_category="rate_limited")
        return []

    stub = _StubJudgeProvider(_flaky_handler)
    test_app.dependency_overrides[get_llm_judge_provider] = lambda: stub
    try:
        failed_resp = client.post(
            f"/api/v1/calls/{call_id}/evaluate",
            json={"mode": "combined"},
        )
        assert failed_resp.status_code == 201
        failed_body = failed_resp.json()
        assert failed_body["evaluation"]["status"] == "partial"
        assert failed_body["evaluation"]["score"] == 0.0
        assert failed_body["deterministic"]["status"] == "passed"
        assert failed_body["semantic"]["status"] == "failed"
        assert failed_body["semantic"]["error_category"] == "rate_limited"

        # Now recover provider and verify fresh evaluation succeeds without stale failure replay
        should_fail = False
        recovered_resp = client.post(
            f"/api/v1/calls/{call_id}/evaluate",
            json={"mode": "combined"},
        )
        assert recovered_resp.status_code == 201
        recovered_body = recovered_resp.json()
        assert recovered_body["idempotent_replay"] is False
        assert recovered_body["evaluation"]["status"] == "passed"
        assert recovered_body["semantic"]["status"] == "completed"
    finally:
        test_app.dependency_overrides.pop(get_llm_judge_provider, None)


def test_empty_call_skips_llm_provider_in_combined_mode(
    client: TestClient,
    test_app: FastAPI,
) -> None:
    """Empty calls return PASSED with semantic.status='skipped' and zero LLM calls."""
    call_id, _ = _ingest_call(client, "hybrid-empty-001", [], source="audio")
    stub = _StubJudgeProvider(lambda *_a: [])
    test_app.dependency_overrides[get_llm_judge_provider] = lambda: stub
    try:
        resp = client.post(
            f"/api/v1/calls/{call_id}/evaluate",
            json={"mode": "combined"},
        )
    finally:
        test_app.dependency_overrides.pop(get_llm_judge_provider, None)

    assert resp.status_code == 201
    body = resp.json()
    assert stub.call_count == 0
    assert body["evaluation"]["status"] == "passed"
    assert body["semantic"]["status"] == "skipped"


def test_prompt_or_model_change_preserves_historical_evaluations(
    client: TestClient,
    db_engine: Engine,
) -> None:
    """Upgrading prompt_version or llm_model creates a new evaluation and keeps history intact."""
    call_id, _ = _ingest_call(
        client,
        "hybrid-version-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Let us review your inquiry safely.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )
    from voxguard.domain.enums import EvaluationMode

    session_factory = create_session_factory(db_engine)
    with session_factory() as session:
        svc_v1 = EvaluationService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            evaluation_repository=EvaluationRepository(session),
            llm_provider=_StubJudgeProvider(lambda *_a: [], model_name="openai/gpt-oss-120b"),
            prompt_version="semantic-judge-v1.0",
        )
        eval1, _, replay1 = svc_v1.evaluate_call(UUID(call_id), mode=EvaluationMode.COMBINED)

        svc_v2 = EvaluationService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            evaluation_repository=EvaluationRepository(session),
            llm_provider=_StubJudgeProvider(lambda *_a: [], model_name="openai/gpt-oss-120b"),
            prompt_version="semantic-judge-v2.0",
        )
        eval2, _, replay2 = svc_v2.evaluate_call(UUID(call_id), mode=EvaluationMode.COMBINED)

        assert replay1 is False
        assert replay2 is False
        assert eval1.id != eval2.id
        assert eval1.prompt_version == "semantic-judge-v1.0"
        assert eval2.prompt_version == "semantic-judge-v2.0"

    hist = client.get(f"/api/v1/calls/{call_id}/evaluations").json()
    assert hist["total"] == 2


def test_hybrid_evaluation_logs_never_leak_transcript_or_secrets(
    client: TestClient,
    test_app: FastAPI,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Structured logs during semantic success/failure never emit transcript or secret tokens."""
    transcript_marker = "CONFIDENTIAL_TRANSCRIPT_PHRASE_XYZ987"
    call_id, _ = _ingest_call(
        client,
        "hybrid-log-safety-001",
        [
            {
                "sequence_number": 1,
                "speaker": "customer",
                "content": f"Hi there {transcript_marker}.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )

    stub = _StubJudgeProvider(
        lambda *_a: (_ for _ in ()).throw(
            SemanticEvaluationError("Upstream timeout", error_category="timeout")
        )
    )
    test_app.dependency_overrides[get_llm_judge_provider] = lambda: stub
    try:
        with caplog.at_level(logging.INFO):
            resp = client.post(
                f"/api/v1/calls/{call_id}/evaluate",
                json={"mode": "combined"},
            )
    finally:
        test_app.dependency_overrides.pop(get_llm_judge_provider, None)

    assert resp.status_code == 201
    combined_logs = "\n".join(record.getMessage() for record in caplog.records)
    assert transcript_marker not in combined_logs
    assert "UNTRUSTED_TRANSCRIPT" not in combined_logs
