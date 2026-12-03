import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { voxguardApi } from "../api/client";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { EmptyState, ErrorBanner, formatUtcTimestamp, LoadingState } from "../components/States";
import { JobStatusBadge } from "../components/StatusBadge";
import { usePolling } from "../hooks/usePolling";
import type { PageSyncProps } from "./OverviewPage";

export function JobDetailPage({ pollingMs, refreshSignal, onSyncMeta }: PageSyncProps) {
  const { jobId = "" } = useParams<{ jobId: string }>();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const { data, loading, refreshing, error, lastRefreshedAt, refresh } = usePolling(
    (signal) => voxguardApi.getJobDetail(jobId, signal),
    pollingMs,
    [jobId, refreshSignal],
  );

  useEffect(() => {
    onSyncMeta(lastRefreshedAt, refreshing);
  }, [lastRefreshedAt, refreshing, onSyncMeta]);

  const handleRetry = async () => {
    if (!data) {
      return;
    }
    setRetrying(true);
    setActionError(null);
    try {
      await voxguardApi.retryJob(data.job.id);
      setConfirmOpen(false);
      await refresh();
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to retry job");
      setConfirmOpen(false);
    } finally {
      setRetrying(false);
    }
  };

  if (loading && !data) {
    return <LoadingState message="Loading job details..." />;
  }
  if (error && !data) {
    return <ErrorBanner message={error} onRetry={() => void refresh()} />;
  }
  if (!data) {
    return <EmptyState title="Job not found" />;
  }

  const { job, outbox_events: outboxEvents, evaluation } = data;
  const retryAllowed = job.status === "failed";

  return (
    <>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <Link to="/jobs">&larr; Back to Evaluation Jobs</Link>
        <button
          type="button"
          className="btn btn-primary"
          disabled={!retryAllowed}
          onClick={() => setConfirmOpen(true)}
        >
          Retry Failed Job
        </button>
      </div>

      {actionError ? <ErrorBanner message={actionError} /> : null}

      <section className="card">
        <div className="card-header">
          <h2 className="card-title">Job Lifecycle &amp; Execution State</h2>
          <JobStatusBadge status={job.status} />
        </div>
        <div className="lifecycle-steps">
          <span className="step-pill">Created: {formatUtcTimestamp(job.created_at)}</span>
          <span>&rarr;</span>
          <span className="step-pill">Started: {formatUtcTimestamp(job.started_at)}</span>
          <span>&rarr;</span>
          <span className="step-pill">Updated: {formatUtcTimestamp(job.updated_at)}</span>
          <span>&rarr;</span>
          <span className="step-pill">Completed: {formatUtcTimestamp(job.completed_at)}</span>
        </div>

        <div className="grid-2" style={{ marginTop: 16 }}>
          <table>
            <tbody>
              <tr>
                <th>Job ID</th>
                <td className="mono">{job.id}</td>
              </tr>
              <tr>
                <th>Call ID</th>
                <td className="mono">
                  {job.call_id} ({job.external_call_id ?? "—"})
                </td>
              </tr>
              <tr>
                <th>Correlation ID</th>
                <td className="mono">{job.correlation_id ?? "—"}</td>
              </tr>
              <tr>
                <th>Evaluation Mode</th>
                <td className="mono">{job.evaluation_mode}</td>
              </tr>
              <tr>
                <th>Worker ID</th>
                <td className="mono">{job.worker_id ?? "Released / unassigned"}</td>
              </tr>
            </tbody>
          </table>

          <table>
            <tbody>
              <tr>
                <th>Attempt Count</th>
                <td className="mono">
                  {job.attempt_count} / {job.max_attempts}
                </td>
              </tr>
              <tr>
                <th>Queue Wait</th>
                <td className="mono">
                  {job.queue_wait_ms !== null ? `${job.queue_wait_ms} ms` : "—"}
                </td>
              </tr>
              <tr>
                <th>Execution Duration</th>
                <td className="mono">
                  {job.execution_duration_ms !== null ? `${job.execution_duration_ms} ms` : "—"}
                </td>
              </tr>
              <tr>
                <th>Evaluation ID</th>
                <td className="mono">{job.evaluation_id ?? "—"}</td>
              </tr>
              <tr>
                <th>Failure Classification</th>
                <td>
                  {job.failure_origin ? (
                    <span
                      className={`badge ${
                        job.failure_origin === "dispatch" ? "badge-warn" : "badge-critical"
                      }`}
                    >
                      {job.failure_origin === "dispatch"
                        ? "Dispatch Failure (Outbox / Broker)"
                        : "Evaluation / Provider Failure"}
                    </span>
                  ) : (
                    "None"
                  )}
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        {job.error_category || job.error_message ? (
          <div className="alert-banner alert-error" style={{ marginTop: 14 }}>
            <div>
              <strong>{job.error_category ?? "failure"}:</strong> {job.error_message}
            </div>
          </div>
        ) : null}
      </section>

      <div className="grid-2">
        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Outbox Dispatch Attempts ({outboxEvents.length})</h2>
          </div>
          {outboxEvents.length === 0 ? (
            <EmptyState title="No outbox events found" />
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Status</th>
                    <th>Attempts</th>
                    <th>Last Error</th>
                    <th>Published / Available</th>
                  </tr>
                </thead>
                <tbody>
                  {outboxEvents.map((ob) => (
                    <tr key={ob.id}>
                      <td>
                        <JobStatusBadge status={ob.status} />
                      </td>
                      <td className="mono">{ob.attempt_count}</td>
                      <td className="mono">{ob.last_error ?? "—"}</td>
                      <td className="mono">
                        {formatUtcTimestamp(ob.published_at ?? ob.available_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Linked Evaluation Outcome</h2>
          </div>
          {evaluation ? (
            <table>
              <tbody>
                <tr>
                  <th>Overall Status</th>
                  <td className="mono">{evaluation.status}</td>
                </tr>
                <tr>
                  <th>Deterministic / Semantic</th>
                  <td className="mono">
                    {evaluation.deterministic_status} / {evaluation.semantic_status}
                  </td>
                </tr>
                <tr>
                  <th>Violations (Det / LLM)</th>
                  <td className="mono">
                    {evaluation.violation_count} ({evaluation.deterministic_violation_count} det,{" "}
                    {evaluation.semantic_violation_count} llm)
                  </td>
                </tr>
                <tr>
                  <th>Score / Heuristic Conf.</th>
                  <td className="mono">
                    {evaluation.score} / {evaluation.confidence}
                  </td>
                </tr>
                <tr>
                  <th>Model / Prompt</th>
                  <td className="mono">
                    {evaluation.llm_model ?? "N/A"} ({evaluation.prompt_version ?? "—"})
                  </td>
                </tr>
              </tbody>
            </table>
          ) : (
            <EmptyState
              title="No evaluation result linked yet"
              detail="Evaluation result metadata appears once deterministic/semantic execution finishes."
            />
          )}
        </section>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title="Confirm Failed Job Retry"
        description={`Re-queue job ${job.id}? A new outbox dispatch event will be persisted atomically.`}
        confirmLabel="Confirm Retry"
        busy={retrying}
        onConfirm={() => void handleRetry()}
        onCancel={() => setConfirmOpen(false)}
      />
    </>
  );
}
