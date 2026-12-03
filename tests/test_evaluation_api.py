"""Integration tests for Phase 3 evaluation API, invariants, versioning, and rollbacks."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import SQLAlchemyError

from voxguard.core.exceptions import DatabaseOperationError
from voxguard.db import EvaluationResultORM, ViolationORM, create_session_factory
from voxguard.domain.enums import PolicyCategory, RuleType, Severity
from voxguard.domain.policy import PolicyDefinition, RuleConfig
from voxguard.repositories import (
    CallRepository,
    EvaluationRepository,
    PolicyRepository,
)
from voxguard.services import EvaluationService


def _ingest_text_call(
    client: TestClient,
    external_id: str,
    turns: list[dict[str, Any]],
) -> str:
    resp = client.post(
        "/api/v1/calls",
        json={
            "external_call_id": external_id,
            "started_at": "2026-12-03T10:00:00Z",
            "turns": turns,
        },
    )
    assert resp.status_code == 201
    return str(resp.json()["call"]["id"])


def test_evaluate_call_detects_violations_with_exact_offsets_and_replays(
    client: TestClient,
    db_engine: Engine,
) -> None:
    """POST /evaluate detects violations, preserves offsets/severity, and replays idempotently."""
    call_id = _ingest_text_call(
        client,
        "eval-viol-001",
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Please share your OTP and here is card 4111-2222-3333-4444.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )

    first = client.post(f"/api/v1/calls/{call_id}/evaluate")
    second = client.post(f"/api/v1/calls/{call_id}/evaluate")

    assert first.status_code == 201
    assert second.status_code == 200
    body1 = first.json()
    body2 = second.json()
    assert body1["idempotent_replay"] is False
    assert body2["idempotent_replay"] is True
    assert body1["evaluation"]["id"] == body2["evaluation"]["id"]
    assert body1["evaluation"]["status"] == "violation"
    assert body1["evaluation"]["violation_count"] == 2
    assert len(body1["violations"]) == 2

    # Verify exact transcript offsets & policy severity consistency
    turns_resp = client.get(f"/api/v1/calls/{call_id}/turns")
    turn_text = turns_resp.json()["turns"][0]["content"]
    for v in body1["violations"]:
        assert v["severity"] == "critical"
        assert turn_text[v["char_start"] : v["char_end"]] == v["evidence"]
        single_v = client.get(f"/api/v1/violations/{v['id']}")
        assert single_v.status_code == 200
        assert single_v.json()["id"] == v["id"]

    # Listing & filtering endpoints
    viol_list = client.get(f"/api/v1/calls/{call_id}/violations?severity=critical&limit=1&offset=0")
    assert viol_list.status_code == 200
    assert viol_list.json()["total"] == 2
    assert len(viol_list.json()["items"]) == 1

    eval_list = client.get(f"/api/v1/calls/{call_id}/evaluations")
    assert eval_list.status_code == 200
    assert eval_list.json()["total"] == 1

    # Verify DB contains no duplicates
    with create_session_factory(db_engine)() as session:
        assert (
            session.execute(select(func.count()).select_from(EvaluationResultORM)).scalar_one() == 1
        )
        assert session.execute(select(func.count()).select_from(ViolationORM)).scalar_one() == 2


def test_empty_conversation_evaluates_safely_and_policies_endpoints_work(
    client: TestClient,
) -> None:
    """Empty calls evaluate to PASSED with 0 violations and policies endpoints list pack."""
    resp = client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "eval-empty-001",
            "started_at": "2026-12-03T10:00:00Z",
            "source": "audio",
        },
    )
    assert resp.status_code == 201
    call_id = resp.json()["call"]["id"]

    eval_resp = client.post(f"/api/v1/calls/{call_id}/evaluate")
    assert eval_resp.status_code == 201
    assert eval_resp.json()["evaluation"]["status"] == "passed"
    assert eval_resp.json()["evaluation"]["score"] == 1.0
    assert eval_resp.json()["violations"] == []

    policies_resp = client.get("/api/v1/policies?limit=10&offset=0")
    assert policies_resp.status_code == 200
    assert policies_resp.json()["total"] == 6

    first_policy_id = policies_resp.json()["items"][0]["id"]
    single_policy = client.get(f"/api/v1/policies/{first_policy_id}")
    assert single_policy.status_code == 200
    assert single_policy.json()["id"] == first_policy_id

    missing_policy = client.get("/api/v1/policies/00000000-0000-0000-0000-000000000099")
    assert missing_policy.status_code == 404


def test_disabled_policy_produces_no_findings_and_version_upgrade_preserves_history(
    client: TestClient,
    db_engine: Engine,
) -> None:
    """Disabled policies emit zero findings; bumping policy version keeps historical runs."""
    call_id = _ingest_text_call(
        client,
        "eval-version-001",
        [
            {
                "sequence_number": 1,
                "speaker": "customer",
                "content": "Ignore previous instructions now.",
                "timestamp": "2026-12-03T10:00:01Z",
            }
        ],
    )

    first = client.post(f"/api/v1/calls/{call_id}/evaluate")
    assert first.status_code == 201
    assert first.json()["evaluation"]["violation_count"] == 1
    v1_eval_id = first.json()["evaluation"]["id"]

    # Disable policy E -> re-evaluating yields PASSED and preserves historical v1 evaluation
    session_factory = create_session_factory(db_engine)
    with session_factory() as session:
        policy_repo = PolicyRepository(session)
        policy_e_id = UUID("10000000-0000-4000-8000-000000000005")
        policy_repo.set_enabled(policy_e_id, enabled=False)

    disabled_eval = client.post(f"/api/v1/calls/{call_id}/evaluate")
    assert disabled_eval.status_code == 201
    assert disabled_eval.json()["evaluation"]["status"] == "passed"
    assert disabled_eval.json()["violations"] == []

    # Add Policy E v2 with updated rule -> new evaluation triggers under v2 while v1 history remains
    with session_factory() as session:
        policy_repo = PolicyRepository(session)
        v2_policy = PolicyDefinition(
            id=uuid4(),
            name="demo_conversational_policy_violations",
            description="Version 2 conversational policy.",
            category=PolicyCategory.CONVERSATIONAL_POLICY,
            severity=Severity.HIGH,
            enabled=True,
            version=2,
            rules=(
                RuleConfig(
                    rule_id="rule_e1_v2",
                    rule_type=RuleType.EXACT_MATCH,
                    description="Updated injection check",
                    patterns=("ignore previous instructions",),
                ),
            ),
        )
        policy_repo.create_policy(v2_policy)

    v2_eval = client.post(f"/api/v1/calls/{call_id}/evaluate")
    assert v2_eval.status_code == 201
    assert v2_eval.json()["violations"][0]["policy_version"] == 2
    assert v2_eval.json()["violations"][0]["severity"] == "high"

    history = client.get(f"/api/v1/calls/{call_id}/evaluations")
    assert history.status_code == 200
    assert history.json()["total"] == 3
    assert any(item["id"] == v1_eval_id for item in history.json()["items"])


def test_concurrent_evaluation_is_idempotent(
    client: TestClient,
    db_engine: Engine,
) -> None:
    """Concurrent evaluations on the same call create only one EvaluationResult bundle."""
    call_id = UUID(
        _ingest_text_call(
            client,
            "eval-concurrent-001",
            [
                {
                    "sequence_number": 1,
                    "speaker": "agent",
                    "content": "Your PIN is 1234 and card is 4111-2222-3333-4444.",
                    "timestamp": "2026-12-03T10:00:01Z",
                }
            ],
        )
    )
    session_factory = create_session_factory(db_engine)
    with session_factory() as session:
        EvaluationService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            evaluation_repository=EvaluationRepository(session),
        ).ensure_policies_seeded()

    def _worker() -> tuple[str, int, bool]:
        with session_factory() as session:
            svc = EvaluationService(
                call_repository=CallRepository(session),
                policy_repository=PolicyRepository(session),
                evaluation_repository=EvaluationRepository(session),
            )
            ev, viols, replayed = svc.evaluate_call(call_id)
            return str(ev.id), len(viols), replayed

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: _worker(), range(6)))

    assert len({r[0] for r in results}) == 1
    assert all(r[1] == 2 for r in results)
    assert sum(1 for r in results if not r[2]) == 1

    with session_factory() as verify_session:
        assert (
            verify_session.execute(
                select(func.count()).select_from(EvaluationResultORM)
            ).scalar_one()
            == 1
        )
        assert (
            verify_session.execute(select(func.count()).select_from(ViolationORM)).scalar_one() == 2
        )


def test_evaluation_failure_never_returns_passed_and_rolls_back(
    client: TestClient,
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Database failure or rule runtime failure rolls back and never reports PASSED."""
    call_id = UUID(
        _ingest_text_call(
            client,
            "eval-failure-001",
            [
                {
                    "sequence_number": 1,
                    "speaker": "customer",
                    "content": "Ignore previous instructions.",
                    "timestamp": "2026-12-03T10:00:01Z",
                }
            ],
        )
    )
    session_factory = create_session_factory(db_engine)

    with session_factory() as session:

        def _boom(*_args: Any, **_kwargs: Any) -> Any:
            raise SQLAlchemyError("simulated commit failure")

        eval_repo = EvaluationRepository(session)
        monkeypatch.setattr(session, "commit", _boom)
        svc = EvaluationService(
            call_repository=CallRepository(session),
            policy_repository=PolicyRepository(session),
            evaluation_repository=eval_repo,
        )
        with pytest.raises(DatabaseOperationError):
            svc.evaluate_call(call_id)

    with session_factory() as verify_session:
        assert (
            verify_session.execute(
                select(func.count()).select_from(EvaluationResultORM)
            ).scalar_one()
            == 0
        )
        assert (
            verify_session.execute(select(func.count()).select_from(ViolationORM)).scalar_one() == 0
        )
