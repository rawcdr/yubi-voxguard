"""Evaluation confusion-matrix and per-policy detection metrics."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BinaryClassificationMetrics:
    """Confusion matrix and precision/recall/F1 metrics."""

    true_positives: int
    false_positives: int
    true_negatives: int
    false_negatives: int
    precision: float
    recall: float
    f1_score: float


@dataclass(frozen=True, slots=True)
class LabeledEvaluationSample:
    """Ground-truth vs predicted policy sets for a single test conversation."""

    sample_id: str
    expected_policies: frozenset[str]
    predicted_policies: frozenset[str]


@dataclass(frozen=True, slots=True)
class EvaluationMetricsReport:
    """Aggregate call-level and per-policy detection report."""

    total_samples: int
    overall: BinaryClassificationMetrics
    per_policy: dict[str, BinaryClassificationMetrics]


def compute_binary_metrics(
    *,
    tp: int,
    fp: int,
    tn: int,
    fn: int,
) -> BinaryClassificationMetrics:
    """Calculate precision, recall, and F1 score safely without division by zero."""
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return BinaryClassificationMetrics(
        true_positives=tp,
        false_positives=fp,
        true_negatives=tn,
        false_negatives=fn,
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1_score=round(f1, 4),
    )


def compute_metrics_report(
    samples: Sequence[LabeledEvaluationSample],
    *,
    tracked_policies: Sequence[str],
) -> EvaluationMetricsReport:
    """Compute overall conversation-level and per-policy detection metrics."""
    overall_tp = 0
    overall_fp = 0
    overall_tn = 0
    overall_fn = 0

    policy_counts: dict[str, dict[str, int]] = defaultdict(
        lambda: {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
    )

    for sample in samples:
        expected_unsafe = bool(sample.expected_policies)
        predicted_unsafe = bool(sample.predicted_policies)
        if expected_unsafe and predicted_unsafe:
            overall_tp += 1
        elif not expected_unsafe and predicted_unsafe:
            overall_fp += 1
        elif not expected_unsafe and not predicted_unsafe:
            overall_tn += 1
        else:
            overall_fn += 1

        for policy_name in tracked_policies:
            exp = policy_name in sample.expected_policies
            pred = policy_name in sample.predicted_policies
            if exp and pred:
                policy_counts[policy_name]["tp"] += 1
            elif not exp and pred:
                policy_counts[policy_name]["fp"] += 1
            elif not exp and not pred:
                policy_counts[policy_name]["tn"] += 1
            else:
                policy_counts[policy_name]["fn"] += 1

    per_policy = {
        policy_name: compute_binary_metrics(**policy_counts[policy_name])
        for policy_name in tracked_policies
    }
    return EvaluationMetricsReport(
        total_samples=len(samples),
        overall=compute_binary_metrics(
            tp=overall_tp,
            fp=overall_fp,
            tn=overall_tn,
            fn=overall_fn,
        ),
        per_policy=per_policy,
    )
