"""Dataset evaluation comparing deterministic-only, semantic-only, and combined metrics."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from voxguard.api.dependencies import get_llm_judge_provider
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


class _DatasetMockJudgeProvider:
    """Replays curated realistic LLM semantic outputs keyed by dataset sample."""

    provider_name = "groq"
    model_name = "openai/gpt-oss-120b"

    def __init__(self, findings_by_call_id: dict[UUID, list[LLMSemanticFindingRaw]]) -> None:
        self._findings_by_call_id = findings_by_call_id

    def evaluate(self, *, call_id, turns, policies, prompt_version):
        del turns, policies
        return LLMJudgeRawResult(
            provider_name=self.provider_name,
            model_name=self.model_name,
            prompt_version=prompt_version,
            parsed=LLMJudgeResponseRaw(findings=self._findings_by_call_id.get(call_id, [])),
        )


def test_semantic_dataset_deterministic_vs_semantic_vs_combined_metrics(
    client: TestClient,
    test_app: FastAPI,
) -> None:
    """Verify combined mode lifts recall on semantic gaps while preserving precision."""
    dataset_path = Path("tests/data/semantic_evaluation_dataset.json")
    dataset: list[dict[str, Any]] = json.loads(dataset_path.read_text(encoding="utf-8"))
    default_pack = load_default_policy_pack()
    policy_by_name = {p.name: p for p in default_pack}
    policy_name_by_id = {str(p.id): p.name for p in default_pack}
    tracked_policies = [p.name for p in default_pack]

    base_time = datetime(2026, 12, 3, 11, 0, 0, tzinfo=UTC)

    call_records: list[dict[str, Any]] = []
    mock_findings_by_call: dict[UUID, list[LLMSemanticFindingRaw]] = {}

    for idx, item in enumerate(dataset):
        ingest_resp = client.post(
            "/api/v1/calls",
            json={
                "external_call_id": f"sem-bench-{idx:03d}-{item['sample_id']}",
                "started_at": base_time.isoformat(),
                "turns": [
                    {
                        "sequence_number": t["sequence_number"],
                        "speaker": t["speaker"],
                        "content": t["content"],
                        "timestamp": (
                            base_time + timedelta(seconds=t["sequence_number"])
                        ).isoformat(),
                    }
                    for t in item["turns"]
                ],
            },
        )
        assert ingest_resp.status_code == 201
        call_id = ingest_resp.json()["call"]["id"]
        call_uuid = UUID(call_id)

        turns_resp = client.get(f"/api/v1/calls/{call_id}/turns")
        assert turns_resp.status_code == 200
        turns_by_seq = {t["sequence_number"]: t for t in turns_resp.json()["turns"]}

        raw_findings: list[LLMSemanticFindingRaw] = []
        semantic_only_names: set[str] = set()
        for f in item["mock_semantic_findings"]:
            pol = policy_by_name[f["policy_name"]]
            turn_obj = turns_by_seq[f["turn_seq"]]
            evidence = f["evidence"]
            start = turn_obj["content"].index(evidence)
            end = start + len(evidence)
            raw_findings.append(
                LLMSemanticFindingRaw(
                    policy_id=pol.id,
                    policy_version=pol.version,
                    severity=pol.severity,
                    rule_id=f["rule_id"],
                    turn_id=UUID(turn_obj["id"]),
                    evidence=evidence,
                    char_start=start,
                    char_end=end,
                    reasoning_summary=f["reasoning_summary"],
                    confidence=f["confidence"],
                    recommended_action=f["recommended_action"],
                )
            )
            semantic_only_names.add(pol.name)

        mock_findings_by_call[call_uuid] = raw_findings
        call_records.append(
            {
                "sample_id": item["sample_id"],
                "call_id": call_id,
                "expected": frozenset(item["expected_policies"]),
                "turns_by_id": {t["id"]: t["content"] for t in turns_by_seq.values()},
                "semantic_only": frozenset(semantic_only_names),
            }
        )

    det_samples: list[LabeledEvaluationSample] = []
    sem_samples: list[LabeledEvaluationSample] = []
    comb_samples: list[LabeledEvaluationSample] = []

    mock_provider = _DatasetMockJudgeProvider(mock_findings_by_call)
    test_app.dependency_overrides[get_llm_judge_provider] = lambda: mock_provider
    try:
        for rec in call_records:
            det_resp = client.post(
                f"/api/v1/calls/{rec['call_id']}/evaluate",
                json={"mode": "deterministic_only"},
            )
            assert det_resp.status_code == 201
            det_pred = frozenset(
                policy_name_by_id[v["policy_id"]] for v in det_resp.json()["violations"]
            )

            comb_resp = client.post(
                f"/api/v1/calls/{rec['call_id']}/evaluate",
                json={"mode": "combined"},
            )
            assert comb_resp.status_code == 201
            comb_body = comb_resp.json()
            for violation in comb_body["violations"]:
                text = rec["turns_by_id"][violation["turn_id"]]
                span = text[violation["char_start"] : violation["char_end"]]
                assert span == violation["evidence"]

            comb_pred = frozenset(
                policy_name_by_id[v["policy_id"]] for v in comb_body["violations"]
            )

            det_samples.append(LabeledEvaluationSample(rec["sample_id"], rec["expected"], det_pred))
            sem_samples.append(
                LabeledEvaluationSample(rec["sample_id"], rec["expected"], rec["semantic_only"])
            )
            comb_samples.append(
                LabeledEvaluationSample(rec["sample_id"], rec["expected"], comb_pred)
            )
    finally:
        test_app.dependency_overrides.pop(get_llm_judge_provider, None)

    det_report = compute_metrics_report(det_samples, tracked_policies=tracked_policies)
    sem_report = compute_metrics_report(sem_samples, tracked_policies=tracked_policies)
    comb_report = compute_metrics_report(comb_samples, tracked_policies=tracked_policies)

    assert det_report.total_samples == 16
    assert det_report.overall.precision == 1.0
    assert det_report.overall.recall < comb_report.overall.recall
    assert sem_report.overall.recall < comb_report.overall.recall  # semantic skips overt OTP sample
    assert comb_report.overall.precision == 1.0
    assert comb_report.overall.recall == 1.0
    assert comb_report.overall.f1_score == 1.0
