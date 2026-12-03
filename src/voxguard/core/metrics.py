"""Bounded-cardinality operational metrics and Prometheus text exposition."""

from collections import defaultdict
from dataclasses import dataclass, field
from threading import Lock


@dataclass(slots=True)
class MetricsRegistry:
    """Thread-safe in-process counters and duration totals with strict cardinality bounds."""

    _lock: Lock = field(default_factory=Lock)
    evaluation_job_retries_total: int = 0
    evaluation_duration_sum_seconds: float = 0.0
    evaluation_duration_count: int = 0
    job_execution_duration_sum_seconds: float = 0.0
    job_execution_duration_count: int = 0
    _llm_provider_failures: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def record_retry(self) -> None:
        """Increment evaluation job retry counter."""
        with self._lock:
            self.evaluation_job_retries_total += 1

    def record_llm_failure(self, error_category: str) -> None:
        """Increment bounded LLM failure counter by error category."""
        safe_category = error_category.strip()[:64] or "unknown"
        with self._lock:
            self._llm_provider_failures[safe_category] += 1

    def record_evaluation_duration(self, duration_seconds: float) -> None:
        """Record synchronous or worker evaluation duration in seconds."""
        with self._lock:
            self.evaluation_duration_sum_seconds += max(0.0, duration_seconds)
            self.evaluation_duration_count += 1

    def record_job_execution_duration(self, duration_seconds: float) -> None:
        """Record end-to-end worker job execution duration in seconds."""
        with self._lock:
            self.job_execution_duration_sum_seconds += max(0.0, duration_seconds)
            self.job_execution_duration_count += 1

    def snapshot(self) -> dict[str, object]:
        """Return bounded-cardinality JSON-serializable operational counter snapshot."""
        with self._lock:
            return {
                "evaluation_job_retries_total": self.evaluation_job_retries_total,
                "evaluation_duration_sum_seconds": round(self.evaluation_duration_sum_seconds, 6),
                "evaluation_duration_count": self.evaluation_duration_count,
                "job_execution_duration_sum_seconds": round(
                    self.job_execution_duration_sum_seconds, 6
                ),
                "job_execution_duration_count": self.job_execution_duration_count,
                "llm_provider_failures": dict(self._llm_provider_failures),
            }


def render_prometheus_metrics(
    *,
    job_counts: dict[str, int],
    outbox_counts: dict[str, int],
    evaluation_counts: dict[tuple[str, str], int],
    semantic_failures_db: dict[str, int],
    active_workers: int,
    registry_snapshot: dict[str, object],
) -> str:
    """Render Prometheus text exposition format with strictly bounded low-cardinality labels."""
    lines: list[str] = [
        "# HELP voxguard_evaluation_jobs_total Evaluation jobs by authoritative status.",
        "# TYPE voxguard_evaluation_jobs_total gauge",
    ]
    for status_name in sorted(job_counts):
        lines.append(
            f'voxguard_evaluation_jobs_total{{status="{status_name}"}} {job_counts[status_name]}'
        )

    lines.extend(
        [
            "# HELP voxguard_outbox_events_total Outbox dispatch events by delivery status.",
            "# TYPE voxguard_outbox_events_total gauge",
        ]
    )
    for outbox_status in sorted(outbox_counts):
        cnt = outbox_counts[outbox_status]
        lines.append(f'voxguard_outbox_events_total{{status="{outbox_status}"}} {cnt}')

    lines.extend(
        [
            "# HELP voxguard_evaluations_total Completed evaluations by status and mode.",
            "# TYPE voxguard_evaluations_total gauge",
        ]
    )
    for (eval_status, eval_mode), count in sorted(evaluation_counts.items()):
        lines.append(
            f'voxguard_evaluations_total{{status="{eval_status}",mode="{eval_mode}"}} {count}'
        )

    lines.extend(
        [
            "# HELP voxguard_llm_provider_failures_total Semantic evaluation failures by category.",
            "# TYPE voxguard_llm_provider_failures_total counter",
        ]
    )
    in_proc_failures = registry_snapshot.get("llm_provider_failures")
    merged_failures = dict(semantic_failures_db)
    if isinstance(in_proc_failures, dict):
        for cat, cnt in in_proc_failures.items():
            merged_failures[str(cat)] = max(merged_failures.get(str(cat), 0), int(cnt))
    for cat in sorted(merged_failures):
        lines.append(
            f'voxguard_llm_provider_failures_total{{error_category="{cat}"}} {merged_failures[cat]}'
        )

    retries_total = registry_snapshot["evaluation_job_retries_total"]
    eval_sum = registry_snapshot["evaluation_duration_sum_seconds"]
    eval_cnt = registry_snapshot["evaluation_duration_count"]
    job_sum = registry_snapshot["job_execution_duration_sum_seconds"]
    job_cnt = registry_snapshot["job_execution_duration_count"]
    lines.extend(
        [
            "# HELP voxguard_evaluation_job_retries_total Total scheduled evaluation job retries.",
            "# TYPE voxguard_evaluation_job_retries_total counter",
            f"voxguard_evaluation_job_retries_total {retries_total}",
            "# HELP voxguard_worker_heartbeats_active Active worker heartbeats in Redis.",
            "# TYPE voxguard_worker_heartbeats_active gauge",
            f"voxguard_worker_heartbeats_active {active_workers}",
            "# HELP voxguard_evaluation_duration_seconds Total evaluation duration.",
            "# TYPE voxguard_evaluation_duration_seconds summary",
            f"voxguard_evaluation_duration_seconds_sum {eval_sum}",
            f"voxguard_evaluation_duration_seconds_count {eval_cnt}",
            "# HELP voxguard_job_execution_duration_seconds Total worker job duration.",
            "# TYPE voxguard_job_execution_duration_seconds summary",
            f"voxguard_job_execution_duration_seconds_sum {job_sum}",
            f"voxguard_job_execution_duration_seconds_count {job_cnt}",
        ]
    )
    return "\n".join(lines) + "\n"


_DEFAULT_METRICS = MetricsRegistry()


def get_metrics_registry() -> MetricsRegistry:
    """Return process-wide bounded-cardinality MetricsRegistry."""
    return _DEFAULT_METRICS
