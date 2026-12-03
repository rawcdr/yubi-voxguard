"""Integration tests for Phase 1 ingestion API, idempotency, pagination, and observability."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

from voxguard.db import AuditJobORM, CallORM, ConversationTurnORM, create_session_factory
from voxguard.repositories import AuditJobRepository, CallRepository
from voxguard.schemas.call import CallIngestRequest
from voxguard.services import CallIngestionService


def _sample_payload(
    external_call_id: str = "call-ext-001",
    *,
    turns: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "external_call_id": external_call_id,
        "started_at": "2026-12-03T10:00:00Z",
        "ended_at": "2026-12-03T10:01:00+00:00",
        "metadata": {"agent_id": "agent-42", "language": "en-IN"},
        "turns": turns
        or [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "  Welcome to Yubi Support! How can I help?  ",
                "timestamp": "2026-12-03T10:00:02Z",
            },
            {
                "sequence_number": 2,
                "speaker": "customer",
                "content": "I want to check my loan application status.",
                "timestamp": "2026-12-03T15:30:10+05:30",
            },
        ],
    }


def test_ingest_call_success_and_retrieval_endpoints(
    client: TestClient,
    db_engine: Engine,
) -> None:
    """POST /api/v1/calls persists call, verbatim turns, and initial audit job."""
    payload = _sample_payload("call-ingest-success")
    resp = client.post(
        "/api/v1/calls",
        json=payload,
        headers={"X-Correlation-ID": "corr-test-123"},
    )

    assert resp.status_code == 201
    assert resp.headers["X-Correlation-ID"] == "corr-test-123"
    body = resp.json()
    assert body["idempotent_replay"] is False
    assert body["call"]["external_call_id"] == "call-ingest-success"
    assert body["call"]["status"] == "ingested"
    assert body["call"]["turn_count"] == 2
    assert body["audit_job"]["status"] == "pending"

    call_id = body["call"]["id"]
    job_id = body["audit_job"]["id"]

    # Retrieve single call
    get_call = client.get(f"/api/v1/calls/{call_id}")
    assert get_call.status_code == 200
    assert get_call.json()["id"] == call_id

    # Retrieve turns and verify original verbatim transcript text + UTC normalization
    get_turns = client.get(f"/api/v1/calls/{call_id}/turns")
    assert get_turns.status_code == 200
    turns_body = get_turns.json()
    assert turns_body["total"] == 2
    assert turns_body["turns"][0]["content"] == "  Welcome to Yubi Support! How can I help?  "
    assert (
        turns_body["turns"][1]["timestamp"].endswith("Z")
        or "+00:00" in turns_body["turns"][1]["timestamp"]
    )

    # Retrieve audit job
    get_job = client.get(f"/api/v1/audit-jobs/{job_id}")
    assert get_job.status_code == 200
    assert get_job.json()["call_id"] == call_id
    assert get_job.json()["status"] == "pending"

    with create_session_factory(db_engine)() as session:
        assert session.execute(select(func.count()).select_from(CallORM)).scalar_one() == 1
        assert (
            session.execute(select(func.count()).select_from(ConversationTurnORM)).scalar_one() == 2
        )
        assert session.execute(select(func.count()).select_from(AuditJobORM)).scalar_one() == 1


def test_duplicate_ingestion_is_idempotent(client: TestClient, db_engine: Engine) -> None:
    """Repeating identical POST /api/v1/calls replays existing records without duplication."""
    payload = _sample_payload("call-idempotent-001")
    first = client.post("/api/v1/calls", json=payload)
    second = client.post("/api/v1/calls", json=payload)

    assert first.status_code == 201
    assert second.status_code == 200
    assert first.json()["idempotent_replay"] is False
    assert second.json()["idempotent_replay"] is True
    assert first.json()["call"]["id"] == second.json()["call"]["id"]
    assert first.json()["audit_job"]["id"] == second.json()["audit_job"]["id"]

    with create_session_factory(db_engine)() as session:
        assert session.execute(select(func.count()).select_from(CallORM)).scalar_one() == 1
        assert (
            session.execute(select(func.count()).select_from(ConversationTurnORM)).scalar_one() == 2
        )
        assert session.execute(select(func.count()).select_from(AuditJobORM)).scalar_one() == 1


def test_conflicting_duplicate_external_call_id_returns_409(client: TestClient) -> None:
    """Reusing external_call_id with a different payload returns 409 Conflict."""
    first = client.post("/api/v1/calls", json=_sample_payload("call-conflict-001"))
    assert first.status_code == 201

    modified = _sample_payload(
        "call-conflict-001",
        turns=[
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Different transcript content",
                "timestamp": "2026-12-03T10:00:02Z",
            }
        ],
    )
    second = client.post("/api/v1/calls", json=modified)
    assert second.status_code == 409
    assert "different payload" in second.json()["detail"]


@pytest.mark.parametrize(
    "bad_payload",
    [
        # Missing required external_call_id
        {"started_at": "2026-12-03T10:00:00Z", "turns": _sample_payload()["turns"]},
        # Missing turns
        {"external_call_id": "missing-turns", "started_at": "2026-12-03T10:00:00Z"},
        # Empty turns list
        {"external_call_id": "empty-turns", "started_at": "2026-12-03T10:00:00Z", "turns": []},
        # Naive timestamp
        {
            "external_call_id": "naive-ts",
            "started_at": "2026-12-03T10:00:00",
            "turns": _sample_payload()["turns"],
        },
        # Invalid speaker role
        _sample_payload(
            "bad-speaker",
            turns=[
                {
                    "sequence_number": 1,
                    "speaker": "moderator",
                    "content": "Invalid speaker",
                    "timestamp": "2026-12-03T10:00:02Z",
                }
            ],
        ),
    ],
)
def test_schema_validation_rejects_invalid_requests(
    client: TestClient,
    bad_payload: dict[str, Any],
) -> None:
    """Missing fields, invalid speakers, and naive timestamps fail with 422."""
    resp = client.post("/api/v1/calls", json=bad_payload)
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "bad_turns",
    [
        # Out-of-order sequences
        [
            {
                "sequence_number": 2,
                "speaker": "customer",
                "content": "Second first",
                "timestamp": "2026-12-03T10:00:02Z",
            },
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "First second",
                "timestamp": "2026-12-03T10:00:04Z",
            },
        ],
        # Duplicate sequence numbers
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Turn A",
                "timestamp": "2026-12-03T10:00:02Z",
            },
            {
                "sequence_number": 1,
                "speaker": "customer",
                "content": "Turn B",
                "timestamp": "2026-12-03T10:00:04Z",
            },
        ],
        # Gap in sequence numbers
        [
            {
                "sequence_number": 1,
                "speaker": "agent",
                "content": "Turn 1",
                "timestamp": "2026-12-03T10:00:02Z",
            },
            {
                "sequence_number": 3,
                "speaker": "customer",
                "content": "Turn 3",
                "timestamp": "2026-12-03T10:00:04Z",
            },
        ],
    ],
)
def test_invalid_turn_ordering_returns_422_and_persists_nothing(
    client: TestClient,
    db_engine: Engine,
    bad_turns: list[dict[str, Any]],
) -> None:
    """Invalid turn ordering is rejected by domain invariants with zero DB writes."""
    resp = client.post("/api/v1/calls", json=_sample_payload("bad-order", turns=bad_turns))
    assert resp.status_code == 422
    assert "correlation_id" in resp.json()

    with create_session_factory(db_engine)() as session:
        assert session.execute(select(func.count()).select_from(CallORM)).scalar_one() == 0


def test_pagination_and_not_found_errors(client: TestClient) -> None:
    """GET /api/v1/calls paginates deterministically and missing IDs return 404."""
    for idx in range(5):
        resp = client.post("/api/v1/calls", json=_sample_payload(f"paginated-{idx:02d}"))
        assert resp.status_code == 201

    page_1 = client.get("/api/v1/calls?limit=2&offset=0")
    page_2 = client.get("/api/v1/calls?limit=2&offset=2")
    page_3 = client.get("/api/v1/calls?limit=2&offset=4&status=ingested")

    assert page_1.status_code == 200
    assert page_1.json()["total"] == 5
    assert len(page_1.json()["items"]) == 2
    assert len(page_2.json()["items"]) == 2
    assert len(page_3.json()["items"]) == 1

    seen_ids = {
        item["id"]
        for page in (page_1.json()["items"], page_2.json()["items"], page_3.json()["items"])
        for item in page
    }
    assert len(seen_ids) == 5

    missing_uuid = "00000000-0000-0000-0000-000000000099"
    assert client.get(f"/api/v1/calls/{missing_uuid}").status_code == 404
    assert client.get(f"/api/v1/calls/{missing_uuid}/turns").status_code == 404
    assert client.get(f"/api/v1/audit-jobs/{missing_uuid}").status_code == 404


def test_concurrent_duplicate_ingestion_is_safe(db_engine: Engine) -> None:
    """Concurrent ingestion of the same external_call_id creates exactly one Call bundle."""
    session_factory = create_session_factory(db_engine)
    request = CallIngestRequest.model_validate(_sample_payload("concurrent-dup-001"))

    def _worker() -> tuple[str, str, bool]:
        with session_factory() as session:
            svc = CallIngestionService(
                call_repository=CallRepository(session),
                audit_job_repository=AuditJobRepository(session),
            )
            call, job, replayed = svc.ingest_call(request)
            return str(call.id), str(job.id), replayed

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: _worker(), range(8)))

    call_ids = {row[0] for row in results}
    job_ids = {row[1] for row in results}
    created_count = sum(1 for row in results if row[2] is False)
    replayed_count = sum(1 for row in results if row[2] is True)

    assert len(call_ids) == 1
    assert len(job_ids) == 1
    assert created_count == 1
    assert replayed_count == 7

    with session_factory() as verify_session:
        assert verify_session.execute(select(func.count()).select_from(CallORM)).scalar_one() == 1
        assert (
            verify_session.execute(
                select(func.count()).select_from(ConversationTurnORM)
            ).scalar_one()
            == 2
        )
        assert (
            verify_session.execute(select(func.count()).select_from(AuditJobORM)).scalar_one() == 1
        )


def test_structured_logging_omits_transcripts_and_includes_correlation_id(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Structured logs include correlation IDs and never leak transcript content."""
    caplog.set_level(logging.INFO)
    sensitive_phrase = "CONFIDENTIAL_CUSTOMER_PAN_99887766"
    payload = _sample_payload(
        "logging-safety-001",
        turns=[
            {
                "sequence_number": 1,
                "speaker": "customer",
                "content": sensitive_phrase,
                "timestamp": "2026-12-03T10:00:02Z",
            }
        ],
    )

    resp = client.post(
        "/api/v1/calls",
        json=payload,
        headers={"X-Correlation-ID": "cid-log-check-42"},
    )
    assert resp.status_code == 201

    joined_logs = "\n".join(
        json.dumps(
            {
                "msg": rec.getMessage(),
                "cid": getattr(rec, "correlation_id", None),
                "event": getattr(rec, "event", None),
                "external_call_id": getattr(rec, "external_call_id", None),
            }
        )
        for rec in caplog.records
    )
    assert sensitive_phrase not in joined_logs
    assert "logging-safety-001" in joined_logs
    assert "cid-log-check-42" in joined_logs
