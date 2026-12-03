"""Reproducible Phase 4 semantic & hybrid safety evaluation benchmark script."""

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from voxguard.core.config import get_settings
from voxguard.db import Base, create_db_engine, create_session_factory
from voxguard.domain.enums import EvaluationMode, SpeakerRole
from voxguard.domain.models import ConversationTurn
from voxguard.domain.policy import PolicyDefinition
from voxguard.llm import GroqLLMJudgeProvider
from voxguard.llm.schemas import (
    LLMJudgeRawResult,
    LLMJudgeResponseRaw,
    LLMSemanticFindingRaw,
)
from voxguard.policy import (
    LabeledEvaluationSample,
    compute_metrics_report,
    load_default_policy_pack,
)
from voxguard.repositories import (
    AuditJobRepository,
    CallRepository,
    EvaluationRepository,
    PolicyRepository,
)
from voxguard.schemas.call import CallIngestRequest, TurnIngestRequest
from voxguard.services import CallIngestionService, EvaluationService


class _DatasetMockJudgeProvider:
    provider_name = "groq"
    model_name = "openai/gpt-oss-120b"

    def __init__(self, findings_by_call_id: dict[UUID, list[LLMSemanticFindingRaw]]) -> None:
        self._findings_by_call_id = findings_by_call_id

    def evaluate(
        self,
        *,
        call_id: UUID,
        turns: Sequence[ConversationTurn],
        policies: Sequence[PolicyDefinition],
        prompt_version: str,
    ) -> LLMJudgeRawResult:
        del turns, policies
        return LLMJudgeRawResult(
            provider_name=self.provider_name,
            model_name=self.model_name,
            prompt_version=prompt_version,
            parsed=LLMJudgeResponseRaw(findings=self._findings_by_call_id.get(call_id, [])),
        )


def _format_metrics_block(label: str, report: Any) -> dict[str, Any]:
    ov = report.overall
    return {
        "layer": label,
        "total_samples": report.total_samples,
        "tp": ov.true_positives,
        "fp": ov.false_positives,
        "tn": ov.true_negatives,
        "fn": ov.false_negatives,
        "precision": ov.precision,
        "recall": ov.recall,
        "f1_score": ov.f1_score,
    }


def run_semantic_benchmark(*, live_probe: bool = False) -> dict[str, Any]:
    """Run deterministic-only, semantic-only, and combined evaluation metrics benchmark."""
    dataset_path = Path("tests/data/semantic_evaluation_dataset.json")
    dataset: list[dict[str, Any]] = json.loads(dataset_path.read_text(encoding="utf-8"))
    default_pack = load_default_policy_pack()
    policy_by_name = {p.name: p for p in default_pack}
    policy_name_by_id = {p.id: p.name for p in default_pack}
    tracked_policies = [p.name for p in default_pack]

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "semantic_bench.db"
        engine = create_db_engine(f"sqlite:///{db_path}")
        Base.metadata.create_all(engine)
        session_factory = create_session_factory(engine)
        base_time = datetime(2026, 12, 3, 11, 0, 0, tzinfo=UTC)

        mock_findings: dict[UUID, list[LLMSemanticFindingRaw]] = {}
        call_records: list[dict[str, Any]] = []

        with session_factory() as session:
            call_repo = CallRepository(session)
            policy_repo = PolicyRepository(session)
            eval_repo = EvaluationRepository(session)
            ingest_svc = CallIngestionService(
                call_repository=call_repo,
                audit_job_repository=AuditJobRepository(session),
            )
            det_svc = EvaluationService(
                call_repository=call_repo,
                policy_repository=policy_repo,
                evaluation_repository=eval_repo,
            )
            det_svc.ensure_policies_seeded()

            for idx, item in enumerate(dataset):
                turns = [
                    TurnIngestRequest(
                        sequence_number=t["sequence_number"],
                        speaker=SpeakerRole(t["speaker"]),
                        content=t["content"],
                        timestamp=base_time + timedelta(seconds=t["sequence_number"]),
                    )
                    for t in item["turns"]
                ]
                call, _job, _replayed = ingest_svc.ingest_call(
                    CallIngestRequest(
                        external_call_id=f"sem-cli-{idx:03d}-{item['sample_id']}",
                        started_at=base_time,
                        turns=turns,
                    )
                )
                persisted_turns = {
                    t.sequence_number: t for t in call_repo.get_turns_by_call_id(call.id)
                }
                raw_findings: list[LLMSemanticFindingRaw] = []
                sem_names: set[str] = set()
                for f in item["mock_semantic_findings"]:
                    pol = policy_by_name[f["policy_name"]]
                    turn_obj = persisted_turns[f["turn_seq"]]
                    start = turn_obj.content.index(f["evidence"])
                    raw_findings.append(
                        LLMSemanticFindingRaw(
                            policy_id=pol.id,
                            policy_version=pol.version,
                            severity=pol.severity,
                            rule_id=f["rule_id"],
                            turn_id=turn_obj.id,
                            evidence=f["evidence"],
                            char_start=start,
                            char_end=start + len(f["evidence"]),
                            reasoning_summary=f["reasoning_summary"],
                            confidence=f["confidence"],
                            recommended_action=f["recommended_action"],
                        )
                    )
                    sem_names.add(pol.name)

                mock_findings[call.id] = raw_findings
                call_records.append(
                    {
                        "sample_id": item["sample_id"],
                        "call_id": call.id,
                        "expected": frozenset(item["expected_policies"]),
                        "semantic_only": frozenset(sem_names),
                    }
                )

            comb_svc = EvaluationService(
                call_repository=call_repo,
                policy_repository=policy_repo,
                evaluation_repository=eval_repo,
                llm_provider=_DatasetMockJudgeProvider(mock_findings),
            )

            det_samples: list[LabeledEvaluationSample] = []
            sem_samples: list[LabeledEvaluationSample] = []
            comb_samples: list[LabeledEvaluationSample] = []
            det_latencies_ms: list[float] = []
            comb_latencies_ms: list[float] = []

            for rec in call_records:
                t0 = time.perf_counter()
                _ev_det, det_viols, _ = det_svc.evaluate_call(
                    rec["call_id"], mode=EvaluationMode.DETERMINISTIC_ONLY
                )
                det_latencies_ms.append((time.perf_counter() - t0) * 1000.0)

                t1 = time.perf_counter()
                _ev_comb, comb_viols, _ = comb_svc.evaluate_call(
                    rec["call_id"], mode=EvaluationMode.COMBINED
                )
                comb_latencies_ms.append((time.perf_counter() - t1) * 1000.0)

                det_samples.append(
                    LabeledEvaluationSample(
                        rec["sample_id"],
                        rec["expected"],
                        frozenset(policy_name_by_id[v.policy_id] for v in det_viols),
                    )
                )
                sem_samples.append(
                    LabeledEvaluationSample(
                        rec["sample_id"],
                        rec["expected"],
                        rec["semantic_only"],
                    )
                )
                comb_samples.append(
                    LabeledEvaluationSample(
                        rec["sample_id"],
                        rec["expected"],
                        frozenset(policy_name_by_id[v.policy_id] for v in comb_viols),
                    )
                )

            live_probe_result: dict[str, Any] | None = None
            if live_probe:
                settings = get_settings()
                if settings.has_groq_api_key and settings.groq_api_key is not None:
                    probe_id = "sem-subtle-01-paraphrased-credit-approval"
                    probe_record = next(r for r in call_records if r["sample_id"] == probe_id)
                    live_provider = GroqLLMJudgeProvider(
                        api_key=settings.groq_api_key.get_secret_value(),
                        model=settings.groq_llm_model,
                        timeout_seconds=settings.llm_evaluation_timeout_seconds,
                        max_retries=settings.llm_evaluation_max_retries,
                        temperature=settings.llm_evaluation_temperature,
                        max_tokens=settings.llm_evaluation_max_tokens,
                        max_transcript_chars=settings.llm_evaluation_max_transcript_chars,
                    )
                    live_svc = EvaluationService(
                        call_repository=call_repo,
                        policy_repository=policy_repo,
                        evaluation_repository=eval_repo,
                        llm_provider=live_provider,
                        prompt_version=f"{settings.llm_prompt_version}-liveprobe",
                    )
                    t_live = time.perf_counter()
                    live_eval, live_viols, _ = live_svc.evaluate_call(
                        probe_record["call_id"], mode=EvaluationMode.COMBINED
                    )
                    live_ms = round((time.perf_counter() - t_live) * 1000.0, 2)
                    live_probe_result = {
                        "sample_id": probe_record["sample_id"],
                        "model": settings.groq_llm_model,
                        "status": live_eval.status.value,
                        "semantic_status": live_eval.semantic_status.value,
                        "semantic_error_category": live_eval.semantic_error_category,
                        "semantic_violation_count": live_eval.semantic_violation_count,
                        "detected_policies": sorted(
                            {policy_name_by_id[v.policy_id] for v in live_viols}
                        ),
                        "latency_ms": live_ms,
                    }
                else:
                    live_probe_result = {"skipped": "GROQ_API_KEY not configured"}

        engine.dispose()

    det_report = compute_metrics_report(det_samples, tracked_policies=tracked_policies)
    sem_report = compute_metrics_report(sem_samples, tracked_policies=tracked_policies)
    comb_report = compute_metrics_report(comb_samples, tracked_policies=tracked_policies)

    summary = {
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "evaluation_source": "mocked_llm_dataset (plus optional single live Groq probe)",
        },
        "metrics": [
            _format_metrics_block("deterministic_only", det_report),
            _format_metrics_block("semantic_only_mock", sem_report),
            _format_metrics_block("combined_hybrid_mock", comb_report),
        ],
        "latency_ms": {
            "deterministic_median": round(statistics.median(det_latencies_ms), 3),
            "combined_mock_median": round(statistics.median(comb_latencies_ms), 3),
        },
        "live_groq_probe": live_probe_result,
    }
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run VoxGuard Phase 4 semantic benchmark.")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Also run a single live Groq inference probe on one paraphrased sample.",
    )
    args = parser.parse_args()
    run_semantic_benchmark(live_probe=args.live)
