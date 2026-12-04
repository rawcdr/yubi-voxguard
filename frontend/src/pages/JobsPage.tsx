import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { voxguardApi } from "../api/client";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { EmptyState, ErrorBanner, formatUtcTimestamp, LoadingState, shortUuid } from "../components/States";
import { JobStatusBadge } from "../components/StatusBadge";
import { usePolling } from "../hooks/usePolling";
import type { DashboardJobItem } from "../types/api";
import type { PageSyncProps } from "./OverviewPage";

const PAGE_SIZE = 15;

export function JobsPage({ pollingMs, refreshSignal, onSyncMeta }: PageSyncProps) {
  const [statusFilter, setStatusFilter] = useState("");
  const [modeFilter, setModeFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [offset, setOffset] = useState(0);
  const [retryTarget, setRetryTarget] = useState<DashboardJobItem | null>(null);
  const [retryBusy, setRetryBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);

  const isoFrom = dateFrom ? new Date(dateFrom).toISOString() : undefined;
  const isoTo = dateTo ? new Date(dateTo).toISOString() : undefined;

  const { data, loading, refreshing, error, lastRefreshedAt, refresh } = usePolling(
    (signal) =>
      voxguardApi.getJobs(
        {
          status: statusFilter || undefined,
          mode: modeFilter || undefined,
          date_from: isoFrom,
          date_to: isoTo,
          limit: PAGE_SIZE,
          offset,
        },
        signal,
      ),
    pollingMs,
    [statusFilter, modeFilter, isoFrom, isoTo, offset, refreshSignal],
  );

  useEffect(() => {
    onSyncMeta(lastRefreshedAt, refreshing);
  }, [lastRefreshedAt, refreshing, onSyncMeta]);

  const handleConfirmRetry = async () => {
    if (!retryTarget) {
      return;
    }
    setRetryBusy(true);
    setActionError(null);
    setActionSuccess(null);
    try {
      const updated = await voxguardApi.retryJob(retryTarget.id);
      setActionSuccess(`Job ${shortUuid(updated.id)} re-queued (${updated.status}).`);
      setRetryTarget(null);
      await refresh();
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to retry evaluation job");
      setRetryTarget(null);
    } finally {
      setRetryBusy(false);
    }
  };

  return (
    <>
      <section className="card">
        <div className="filters-bar">
          <div className="field">
            <label htmlFor="jobs-status-filter">Status</label>
            <select
              id="jobs-status-filter"
              value={statusFilter}
              onChange={(e) => {
                setOffset(0);
                setStatusFilter(e.target.value);
              }}
            >
              <option value="">All statuses</option>
              <option value="queued">queued</option>
              <option value="dispatched">dispatched</option>
              <option value="running">running</option>
              <option value="retrying">retrying</option>
              <option value="completed">completed</option>
              <option value="failed">failed</option>
              <option value="cancelled">cancelled</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="jobs-mode-filter">Evaluation Mode</label>
            <select
              id="jobs-mode-filter"
              value={modeFilter}
              onChange={(e) => {
                setOffset(0);
                setModeFilter(e.target.value);
              }}
            >
              <option value="">All modes</option>
              <option value="deterministic_only">deterministic_only</option>
              <option value="combined">combined</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="jobs-date-from">Created After</label>
            <input
              id="jobs-date-from"
              type="datetime-local"
              value={dateFrom}
              onChange={(e) => {
                setOffset(0);
                setDateFrom(e.target.value);
              }}
            />
          </div>
          <div className="field">
            <label htmlFor="jobs-date-to">Created Before</label>
            <input
              id="jobs-date-to"
              type="datetime-local"
              value={dateTo}
              onChange={(e) => {
                setOffset(0);
                setDateTo(e.target.value);
              }}
            />
          </div>
          <button
            type="button"
            className="btn"
            onClick={() => {
              setStatusFilter("");
              setModeFilter("");
              setDateFrom("");
              setDateTo("");
              setOffset(0);
            }}
          >
            Reset Filters
          </button>
          <button type="button" className="btn btn-primary" onClick={() => void refresh()}>
            Refresh Jobs
          </button>
        </div>
      </section>

      {actionError ? <ErrorBanner message={actionError} /> : null}
      {actionSuccess ? (
        <div className="alert-banner alert-info" role="status">
          <span>{actionSuccess}</span>
        </div>
      ) : null}

      {loading && !data ? <LoadingState message="Loading evaluation jobs..." /> : null}
      {error && !data ? <ErrorBanner message={error} onRetry={() => void refresh()} /> : null}

      {data ? (
        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Asynchronous Evaluation Jobs ({data.total})</h2>
          </div>

          {data.items.length === 0 ? (
            <EmptyState
              title="No matching evaluation jobs"
              detail="Adjust filter criteria or submit a new evaluation job via API."
            />
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Job / Eval ID</th>
                    <th>Call</th>
                    <th>Status</th>
                    <th>Mode</th>
                    <th>Attempts</th>
                    <th>Timestamps (UTC)</th>
                    <th>Error</th>
                    <th style={{ textAlign: "right" }}>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((job) => {
                    const retryAllowed = job.status === "failed";
                    return (
                      <tr key={job.id}>
                        <td className="mono">
                          <div>
                            <Link to={`/jobs/${job.id}`}>{shortUuid(job.id)}</Link>
                          </div>
                          <div className="refresh-meta">{shortUuid(job.evaluation_id)}</div>
                        </td>
                        <td className="mono">
                          <div>{shortUuid(job.call_id)}</div>
                          {job.external_call_id ? (
                            <span className="refresh-meta">{job.external_call_id}</span>
                          ) : null}
                        </td>
                        <td>
                          <JobStatusBadge status={job.status} />
                        </td>
                        <td className="mono">{job.evaluation_mode}</td>
                        <td className="mono">
                          {job.attempt_count}/{job.max_attempts}
                        </td>
                        <td className="mono">
                          <div>{formatUtcTimestamp(job.created_at)}</div>
                          <div className="refresh-meta">{formatUtcTimestamp(job.completed_at)}</div>
                        </td>
                        <td className="mono">{job.error_category ?? "—"}</td>
                        <td>
                          <div style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
                            <Link className="btn" to={`/jobs/${job.id}`}>
                              Details
                            </Link>
                            <button
                              type="button"
                              className="btn"
                              disabled={!retryAllowed}
                              title={
                                retryAllowed
                                  ? "Retry failed job"
                                  : "Retry is only permitted for failed jobs"
                              }
                              onClick={() => setRetryTarget(job)}
                            >
                              Retry
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          <div className="pagination">
            <span>
              Showing {data.total === 0 ? 0 : offset + 1}–
              {Math.min(offset + PAGE_SIZE, data.total)} of {data.total}
            </span>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                type="button"
                className="btn"
                disabled={offset === 0}
                onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
              >
                Previous
              </button>
              <button
                type="button"
                className="btn"
                disabled={offset + PAGE_SIZE >= data.total}
                onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
              >
                Next
              </button>
            </div>
          </div>
        </section>
      ) : null}

      <ConfirmDialog
        open={retryTarget !== null}
        title="Confirm Failed Job Retry"
        description={
          retryTarget
            ? `Re-queue failed job ${retryTarget.id} (${retryTarget.error_category ?? "unknown failure"})? Deterministic evaluations remain idempotent.`
            : ""
        }
        confirmLabel="Confirm Retry"
        busy={retryBusy}
        onConfirm={() => void handleConfirmRetry()}
        onCancel={() => setRetryTarget(null)}
      />
    </>
  );
}
