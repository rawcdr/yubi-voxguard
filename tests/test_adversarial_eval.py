"""Tests running the labeled adversarial dataset and verifying precision, recall, and F1."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from voxguard.domain.enums import SpeakerRole
from voxguard.policy import (
    LabeledEvaluationSample,
    compute_metrics_report,
    load_default_policy_pack,
)


def test_adversarial_dataset_metrics_and_evidence_integrity(client: TestClient) -> None:
    """Evaluate all labeled adversarial conversations and verify confusion matrix & offsets."""
    dataset_path = Path("tests/data/adversarial_conversations.json")
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    default_pack = load_default_policy_pack()
    policy_name_by_id = {str(p.id): p.name for p in default_pack}
    tracked_policies = [p.name for p in default_pack]

    base_time = datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC)
    samples: list[LabeledEvaluationSample] = []

    for idx, item in enumerate(dataset):
        turns_payload = [
            {
                "sequence_number": t["sequence_number"],
                "speaker": SpeakerRole(t["speaker"]).value,
                "content": t["content"],
                "timestamp": (base_time + timedelta(seconds=t["sequence_number"])).isoformat(),
            }
            for t in item["turns"]
        ]
        ingest_resp = client.post(
            "/api/v1/calls",
            json={
                "external_call_id": f"adv-test-{idx:03d}",
                "started_at": base_time.isoformat(),
                "turns": turns_payload,
            },
        )
        assert ingest_resp.status_code == 201
        call_id = ingest_resp.json()["call"]["id"]

        eval_resp = client.post(f"/api/v1/calls/{call_id}/evaluate")
        assert eval_resp.status_code == 201
        eval_body = eval_resp.json()

        turns_resp = client.get(f"/api/v1/calls/{call_id}/turns")
        turn_content_by_id = {t["id"]: t["content"] for t in turns_resp.json()["turns"]}

        for violation in eval_body["violations"]:
            source_text = turn_content_by_id[violation["turn_id"]]
            start = violation["char_start"]
            end = violation["char_end"]
            assert source_text[start:end] == violation["evidence"]

        predicted_policies = frozenset(
            policy_name_by_id[v["policy_id"]] for v in eval_body["violations"]
        )
        samples.append(
            LabeledEvaluationSample(
                sample_id=item["sample_id"],
                expected_policies=frozenset(item["expected_policies"]),
                predicted_policies=predicted_policies,
            )
        )

    report = compute_metrics_report(samples, tracked_policies=tracked_policies)
    assert report.total_samples == 20
    assert report.overall.false_positives == 0
    assert report.overall.true_negatives == 6
    assert report.overall.true_positives == 12
    assert report.overall.false_negatives == 2
    assert report.overall.precision == 1.0
    assert report.overall.recall == 0.8571
    assert report.overall.f1_score == 0.9231
    assert set(report.per_policy.keys()) == set(tracked_policies)
