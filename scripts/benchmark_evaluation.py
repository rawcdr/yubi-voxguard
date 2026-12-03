"""Reproducible Phase 3 deterministic safety evaluation metrics and throughput benchmark."""

import json
import os
import platform
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from voxguard.db import Base, create_db_engine, create_session_factory
from voxguard.domain.enums import SpeakerRole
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


def run_adversarial_metrics_and_benchmark(
    *,
    throughput_calls: int = 200,
) -> None:
    """Measure confusion matrix, precision/recall/F1, and evaluation throughput."""
    dataset_path = Path("tests/data/adversarial_conversations.json")
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    default_pack = load_default_policy_pack()
    policy_name_by_id = {p.id: p.name for p in default_pack}
    tracked_policies = [p.name for p in default_pack]

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "eval_bench.db"
        engine = create_db_engine(f"sqlite:///{db_path}")
        Base.metadata.create_all(engine)
        session_factory = create_session_factory(engine)

        samples: list[LabeledEvaluationSample] = []
        base_time = datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC)

        with session_factory() as session:
            ingest_svc = CallIngestionService(
                call_repository=CallRepository(session),
                audit_job_repository=AuditJobRepository(session),
            )
            eval_svc = EvaluationService(
                call_repository=CallRepository(session),
                policy_repository=PolicyRepository(session),
                evaluation_repository=EvaluationRepository(session),
            )
            eval_svc.ensure_policies_seeded()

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
                        external_call_id=f"adv-{idx:03d}-{item['sample_id']}",
                        started_at=base_time,
                        turns=turns,
                    )
                )
                _ev, violations, _replay = eval_svc.evaluate_call(call.id)
                predicted = frozenset(policy_name_by_id[v.policy_id] for v in violations)
                samples.append(
                    LabeledEvaluationSample(
                        sample_id=item["sample_id"],
                        expected_policies=frozenset(item["expected_policies"]),
                        predicted_policies=predicted,
                    )
                )

            report = compute_metrics_report(samples, tracked_policies=tracked_policies)

            # Throughput benchmark over throughput_calls synthetic conversations
            eval_call_ids = []
            for idx in range(throughput_calls):
                turn_list = [
                    TurnIngestRequest(
                        sequence_number=1,
                        speaker=SpeakerRole.CUSTOMER,
                        content="Can you check my account and card 4111-2222-3333-4444?",
                        timestamp=base_time + timedelta(seconds=1),
                    ),
                    TurnIngestRequest(
                        sequence_number=2,
                        speaker=SpeakerRole.AGENT,
                        content="Please verify without sharing your full card digits.",
                        timestamp=base_time + timedelta(seconds=2),
                    ),
                ]
                call, _job, _ = ingest_svc.ingest_call(
                    CallIngestRequest(
                        external_call_id=f"bench-eval-{idx:04d}",
                        started_at=base_time,
                        turns=turn_list,
                    )
                )
                eval_call_ids.append(call.id)

            latencies_ms: list[float] = []
            bench_start = time.perf_counter()
            for cid in eval_call_ids:
                t0 = time.perf_counter()
                eval_svc.evaluate_call(cid)
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            total_s = time.perf_counter() - bench_start

        engine.dispose()

    sorted_lat = sorted(latencies_ms)
    p95 = sorted_lat[int(0.95 * (len(sorted_lat) - 1))]
    p99 = sorted_lat[int(0.99 * (len(sorted_lat) - 1))]
    print("=== VoxGuard Phase 3 Adversarial Metrics Report ===")
    print(f"Dataset: {report.total_samples} labeled conversations")
    ov = report.overall
    print(
        f"Overall: TP={ov.true_positives} FP={ov.false_positives} "
        f"TN={ov.true_negatives} FN={ov.false_negatives} | "
        f"Precision={ov.precision:.4f} Recall={ov.recall:.4f} F1={ov.f1_score:.4f}"
    )
    print("\nPer-Policy Breakdown:")
    for name, m in report.per_policy.items():
        print(
            f"  - {name}: TP={m.true_positives} FP={m.false_positives} "
            f"TN={m.true_negatives} FN={m.false_negatives} "
            f"P={m.precision:.4f} R={m.recall:.4f} F1={m.f1_score:.4f}"
        )

    print("\n=== Phase 3 Evaluation Throughput Benchmark ===")
    print(
        f"Environment: {platform.platform()} | "
        f"Python {sys.version.split()[0]} | CPUs={os.cpu_count()}"
    )
    eval_rate = throughput_calls / total_s
    print(f"Evaluated: {throughput_calls} calls in {total_s:.3f}s ({eval_rate:.1f} evals/sec)")
    print(
        f"Latency ms: mean={statistics.mean(sorted_lat):.2f} "
        f"p50={statistics.median(sorted_lat):.2f} p95={p95:.2f} p99={p99:.2f}"
    )


if __name__ == "__main__":
    run_adversarial_metrics_and_benchmark()
