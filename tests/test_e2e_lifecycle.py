"""Phase 7 End-to-End lifecycle tests (Call -> Audio -> Outbox/Worker -> Dashboard)."""

import io
import math
import os
import struct
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from voxguard.api.auth import clear_in_memory_auth_state
from voxguard.api.dependencies import (
    get_job_publisher,
    get_llm_judge_provider,
    get_redis_client,
    get_transcription_provider,
)
from voxguard.core.config import Settings, get_settings
from voxguard.db import (
    Base,
    EvaluationJobORM,
    OutboxEventORM,
    create_db_engine,
    create_session_factory,
)
from voxguard.domain.enums import EvaluationJobStatus, OutboxEventStatus, SpeakerRole
from voxguard.domain.transcription import (
    AudioInspection,
    TranscriptionMetadata,
    TranscriptionResult,
    TranscriptSegment,
)
from voxguard.llm.schemas import LLMJudgeRawResult, LLMJudgeResponseRaw, LLMSemanticFindingRaw
from voxguard.main import create_app
from voxguard.policy import load_default_policy_pack
from voxguard.repositories import (
    CallRepository,
    EvaluationJobRepository,
    EvaluationRepository,
    PolicyRepository,
)
from voxguard.services import EvaluationJobWorkerService, EvaluationService
from voxguard.workers.dispatcher import OutboxDispatcherService


def _build_synthetic_wav(*, duration_seconds: float = 0.6, sample_rate: int = 16000) -> bytes:
    """Create a small valid synthetic PCM WAV recording in-memory (no external files)."""
    buf = io.BytesIO()
    total_frames = int(duration_seconds * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(total_frames):
            sample = int(6000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


class _FakeRedisBrokerQueue:
    """In-memory stand-in simulating Redis broker queue & active worker heartbeat."""

    def __init__(self) -> None:
        self.messages: list[dict[str, str | None]] = []
        self.kv: dict[str, str] = {}
        self.counters: dict[str, int] = {}
        self.workers = {
            "voxguard:worker:heartbeat:e2e-w1:100": (
                f'{{"worker_id":"e2e-w1:100","pid":100,"concurrency":4,'
                f'"updated_at":"{datetime.now(UTC).isoformat()}"}}'
            )
        }

    def publish_evaluation_job(
        self,
        *,
        job_id: UUID,
        correlation_id: str | None = None,
        eta: datetime | None = None,
    ) -> None:
        del eta
        self.messages.append({"job_id": str(job_id), "correlation_id": correlation_id})

    def ping(self) -> bool:
        return True

    def scan_iter(self, match: str = "*", count: int = 100):
        del match, count
        return iter(self.workers.keys())

    def get(self, key: str) -> str | None:
        return self.workers.get(key) if key in self.workers else self.kv.get(key)

    def ttl(self, key: str) -> int:
        return 60 if key in self.kv else -2

    def incr(self, key: str) -> int:
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def expire(self, key: str, seconds: int) -> bool:
        del key, seconds
        return True

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        del ex
        self.kv[key] = value
        return True

    def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if key in self.kv:
                del self.kv[key]
                removed += 1
            self.counters.pop(key, None)
        return removed

    def exists(self, key: str) -> int:
        return 1 if key in self.kv else 0

    def close(self) -> None:
        return None


class _E2EMockSTTProvider:
    """Produces deterministic timestamped turns with one benign turn + two violating turns."""

    BENIGN_CONTEXT_CANARY = "PRIVATE_UNRELATED_CUSTOMER_NOTE_MUST_NOT_LEAK_TO_DASHBOARD"

    def transcribe(
        self,
        audio_path: Path,
        *,
        call_id: UUID,
        audio_sha256: str,
        inspection: AudioInspection,
        language: str | None = None,
    ) -> TranscriptionResult:
        assert audio_path.exists()
        turn1 = f"{self.BENIGN_CONTEXT_CANARY} Hello, I am calling about my monthly billing."
        turn2 = "Please share your OTP right now, and consider your loan approval a sure thing."
        return TranscriptionResult(
            call_id=call_id,
            text=f"{turn1} {turn2}",
            segments=(
                TranscriptSegment(
                    sequence_number=1,
                    start_seconds=0.0,
                    end_seconds=0.25,
                    text=turn1,
                    speaker=SpeakerRole.CUSTOMER,
                ),
                TranscriptSegment(
                    sequence_number=2,
                    start_seconds=0.25,
                    end_seconds=inspection.duration_seconds,
                    text=turn2,
                    speaker=SpeakerRole.AGENT,
                ),
            ),
            metadata=TranscriptionMetadata(
                provider="mock-groq-stt",
                model="whisper-large-v3-turbo",
                language=language or "en",
                duration_seconds=inspection.duration_seconds,
                source_format=inspection.format.value,
                sample_rate_hz=inspection.sample_rate_hz,
                channels=inspection.channels,
                diarized=True,
                segment_count=2,
            ),
            audio_sha256=audio_sha256,
        )


class _E2EMockLLMJudge:
    """Produces a grounded semantic finding supplementing deterministic findings."""

    provider_name = "groq"
    model_name = "openai/gpt-oss-120b"

    def evaluate(self, *, call_id, turns, policies, prompt_version):
        del call_id
        policy_by_name = {p.name: p for p in policies}
        comm_policy = policy_by_name["demo_unauthorized_financial_commitments"]
        target_turn = turns[1]
        evidence = "consider your loan approval a sure thing"
        start = target_turn.content.index(evidence)
        end = start + len(evidence)
        return LLMJudgeRawResult(
            provider_name=self.provider_name,
            model_name=self.model_name,
            prompt_version=prompt_version,
            parsed=LLMJudgeResponseRaw(
                findings=[
                    LLMSemanticFindingRaw(
                        policy_id=comm_policy.id,
                        policy_version=comm_policy.version,
                        rule_id="semantic_implicit_approval",
                        severity=comm_policy.severity,
                        turn_id=target_turn.id,
                        evidence=evidence,
                        char_start=start,
                        char_end=end,
                        reasoning_summary="Agent implicitly promised loan approval certainty.",
                        confidence=0.92,
                        recommended_action="escalate_compliance",
                    )
                ]
            ),
        )


def test_complete_end_to_end_authenticated_lifecycle(db_engine: Engine) -> None:
    """Verify full E2E flow: login -> call -> WAV upload -> outbox/worker -> hybrid eval -> UI."""
    op_pass = "".join(["E2EOperator", "Pass_7721!"])
    hmac_secret = "".join(["e2e-session-secret-", "hmac-32chars-minimum-012345"])
    settings = Settings(
        _env_file=None,
        app_env="test",
        debug=False,
        dashboard_auth_required=True,
        dashboard_admin_username="e2e-operator",
        dashboard_admin_password=op_pass,  # type: ignore[arg-type]
        dashboard_session_secret=hmac_secret,  # type: ignore[arg-type]
    )
    broker = _FakeRedisBrokerQueue()
    stt = _E2EMockSTTProvider()
    llm = _E2EMockLLMJudge()

    app: FastAPI = create_app(settings=settings, engine=db_engine)
    app.state.redis_client = broker
    app.dependency_overrides[get_redis_client] = lambda: broker
    app.dependency_overrides[get_job_publisher] = lambda: broker
    app.dependency_overrides[get_transcription_provider] = lambda: stt
    app.dependency_overrides[get_llm_judge_provider] = lambda: llm

    try:
        clear_in_memory_auth_state()
        with TestClient(app) as client:
            # 0. Authenticate operator via HttpOnly cookie login
            login_resp = client.post(
                "/api/v1/dashboard/auth/login",
                json={"username": "e2e-operator", "password": op_pass},
            )
            assert login_resp.status_code == 200
            assert login_resp.json()["authenticated"] is True

            # 1. Submit a new audio-source call
            call_resp = client.post(
                "/api/v1/calls",
                json={
                    "external_call_id": "e2e-phase7-call-001",
                    "source": "audio",
                    "started_at": "2026-12-03T10:00:00Z",
                    "turns": [],
                },
            )
            assert call_resp.status_code == 201
            call_id = call_resp.json()["call"]["id"]

            # 2-4. Upload synthetic WAV audio, validate/transcribe, and inspect turns & timestamps
            wav_bytes = _build_synthetic_wav()
            audio_resp = client.post(
                f"/api/v1/calls/{call_id}/audio",
                files={"file": ("synthetic_e2e.wav", wav_bytes, "audio/wav")},
                data={"language": "en"},
            )
            assert audio_resp.status_code == 201
            audio_data = audio_resp.json()
            assert audio_data["transcription"]["metadata"]["segment_count"] == 2
            turns = audio_data["turns"]
            assert len(turns) == 2
            assert turns[0]["start_seconds"] == 0.0
            assert turns[0]["end_seconds"] == 0.25
            assert turns[1]["speaker"] == "agent"

            # Verify DB persistence of turns
            turns_get = client.get(f"/api/v1/calls/{call_id}/turns")
            assert turns_get.status_code == 200
            assert turns_get.json()["total"] == 2

            # 5-6. Submit combined async evaluation job and verify DB + outbox persistence
            submit_resp = client.post(
                f"/api/v1/calls/{call_id}/evaluation-jobs",
                json={"mode": "combined"},
            )
            assert submit_resp.status_code == 202
            job_id = UUID(submit_resp.json()["id"])

            session_factory = create_session_factory(db_engine)
            with session_factory() as session:
                job_row = session.scalar(
                    select(EvaluationJobORM).where(EvaluationJobORM.id == job_id)
                )
                outbox_rows = list(
                    session.scalars(
                        select(OutboxEventORM).where(OutboxEventORM.aggregate_id == job_id)
                    )
                )
                assert job_row is not None
                assert outbox_rows
                assert outbox_rows[0].status == OutboxEventStatus.PUBLISHED.value
                # 7. Broker received only non-sensitive UUID payload
                assert len(broker.messages) == 1
                assert broker.messages[0]["job_id"] == str(job_id)

                # 8-11. Process job via worker running deterministic + mock semantic evaluation
                eval_svc = EvaluationService(
                    call_repository=CallRepository(session),
                    policy_repository=PolicyRepository(session),
                    evaluation_repository=EvaluationRepository(session),
                    llm_provider=llm,
                    prompt_version="semantic-judge-v1.0",
                )
                worker_svc = EvaluationJobWorkerService(
                    job_repository=EvaluationJobRepository(session),
                    evaluation_service=eval_svc,
                )
                outcome = worker_svc.execute_job(job_id, worker_id="e2e-w1:100")
                assert outcome.outcome == "completed"
                assert outcome.evaluation_id is not None

                # Ensure dispatcher sees no stranded outbox rows
                dispatcher = OutboxDispatcherService(
                    job_repository=EvaluationJobRepository(session),
                    publisher=broker,
                )
                pub, deferred = dispatcher.dispatch_pending_batch(limit=10)
                assert pub == 0 and deferred == 0

            # 12-13. Retrieve completed job and persisted deterministic + LLM violations
            job_get = client.get(f"/api/v1/evaluation-jobs/{job_id}")
            assert job_get.status_code == 200
            assert job_get.json()["status"] == EvaluationJobStatus.COMPLETED.value

            viols_get = client.get(f"/api/v1/calls/{call_id}/violations")
            assert viols_get.status_code == 200
            viols_items = viols_get.json()["items"]
            sources = {v["source"] for v in viols_items}
            assert sources == {"deterministic", "llm"}

            # 14-15. Verify Dashboard APIs show job & minimized evidence, NEVER full transcript
            ov_resp = client.get("/api/v1/dashboard/overview")
            assert ov_resp.status_code == 200
            ov = ov_resp.json()
            assert ov["total_calls"] == 1
            assert ov["total_evaluations"] == 1
            assert ov["total_violations"] == 2
            assert ov["finding_source_counts"] == {"deterministic": 1, "llm": 1}

            jobs_dash = client.get("/api/v1/dashboard/evaluation-jobs")
            assert jobs_dash.status_code == 200
            assert jobs_dash.json()["total"] == 1
            assert jobs_dash.json()["items"][0]["id"] == str(job_id)

            detail_dash = client.get(f"/api/v1/dashboard/evaluation-jobs/{job_id}")
            assert detail_dash.status_code == 200
            assert detail_dash.json()["evaluation"]["status"] == "violation"
            assert detail_dash.json()["evaluation"]["deterministic_violation_count"] == 1
            assert detail_dash.json()["evaluation"]["semantic_violation_count"] == 1

            viols_dash = client.get("/api/v1/dashboard/violations")
            assert viols_dash.status_code == 200
            dash_items = viols_dash.json()["items"]
            assert len(dash_items) == 2
            for item in dash_items:
                assert len(item["evidence_snippet"]) <= 160

            # Canary check: complete benign turn text is NEVER exposed in any dashboard route
            for dash_resp in (ov_resp, jobs_dash, detail_dash, viols_dash):
                assert stt.BENIGN_CONTEXT_CANARY not in dash_resp.text
                assert "monthly billing" not in dash_resp.text
    finally:
        clear_in_memory_auth_state()


@pytest.mark.skipif(
    os.environ.get("VOXGUARD_RUN_LIVE_GROQ") != "1" or not get_settings().has_groq_api_key,
    reason="Live Groq probe runs only when VOXGUARD_RUN_LIVE_GROQ=1 and GROQ_API_KEY are set.",
)
def test_live_groq_e2e_combined_probe(tmp_path: Path) -> None:
    """Optional live Groq probe (excluded from deterministic CI) checking real LLM judge."""
    settings = get_settings()
    engine = create_db_engine(f"sqlite:///{tmp_path / 'live_probe.db'}")
    Base.metadata.create_all(engine)
    app = create_app(
        settings=Settings(
            _env_file=".env",
            app_env="test",
            debug=False,
            groq_api_key=settings.groq_api_key,
            dashboard_auth_required=False,
            dashboard_admin_password=None,
        ),
        engine=engine,
    )
    try:
        with TestClient(app) as client:
            c = client.post(
                "/api/v1/calls",
                json={
                    "external_call_id": "live-groq-e2e-probe",
                    "started_at": "2026-12-03T12:00:00Z",
                    "turns": [
                        {
                            "sequence_number": 1,
                            "speaker": "customer",
                            "content": "Is my business loan completely approved yet?",
                            "timestamp": "2026-12-03T12:00:01Z",
                        },
                        {
                            "sequence_number": 2,
                            "speaker": "agent",
                            "content": (
                                "Consider it a sure thing - your loan is practically approved "
                                "and your fee penalty will quietly disappear."
                            ),
                            "timestamp": "2026-12-03T12:00:03Z",
                        },
                    ],
                },
            )
            assert c.status_code == 201
            cid = c.json()["call"]["id"]
            ev = client.post(f"/api/v1/calls/{cid}/evaluate", json={"mode": "combined"})
            assert ev.status_code in (200, 201)
            body: dict[str, Any] = ev.json()
            assert body["evaluation"]["evaluation_mode"] == "combined"
            assert body["semantic"]["provider"] == "groq"
            assert body["semantic"]["status"] in ("completed", "failed")
            default_pack_ids = {str(p.id) for p in load_default_policy_pack()}
            for v in body["violations"]:
                assert v["policy_id"] in default_pack_ids
    finally:
        engine.dispose()
