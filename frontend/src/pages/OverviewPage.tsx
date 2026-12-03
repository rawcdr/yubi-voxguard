import { useEffect } from "react";
import { Link } from "react-router-dom";
import { voxguardApi } from "../api/client";
import { ActivityTimelineChart, DistributionBarChart } from "../components/Charts";
import { KpiCard } from "../components/KpiCard";
import { EmptyState, ErrorBanner, formatUtcTimestamp, LoadingState, shortUuid } from "../components/States";
import { SeverityBadge, SourceBadge } from "../components/StatusBadge";
import { usePolling } from "../hooks/usePolling";

export interface PageSyncProps {
  pollingMs: number | null;
  refreshSignal: number;
  onSyncMeta: (lastRefreshedAt: Date | null, refreshing: boolean) => void;
}

export function OverviewPage({ pollingMs, refreshSignal, onSyncMeta }: PageSyncProps) {
  const { data, loading, refreshing, error, lastRefreshedAt, refresh } = usePolling(
    (signal) => voxguardApi.getOverview(signal),
    pollingMs,
    [refreshSignal],
  );

  useEffect(() => {
    onSyncMeta(lastRefreshedAt, refreshing);
  }, [lastRefreshedAt, refreshing, onSyncMeta]);

  if (loading && !data) {
    return <LoadingState message="Loading platform overview..." />;
  }
  if (error && !data) {
    return <ErrorBanner message={error} onRetry={() => void refresh()} />;
  }
  if (!data) {
    return <EmptyState title="Overview unavailable" />;
  }

  const jobs = data.job_status_counts;
  const sevs = data.severity_counts;
  const outbox = data.outbox_status_counts;

  return (
    <>
      {error ? <ErrorBanner message={`Background refresh warning: ${error}`} onRetry={() => void refresh()} /> : null}

      <div className="kpi-grid">
        <KpiCard label="Total Calls Ingested" value={data.total_calls} />
        <KpiCard label="Total Evaluations" value={data.total_evaluations} />
        <KpiCard
          label="Total Violations"
          value={data.total_violations}
          sublabel={`Critical ${sevs.critical ?? 0} · High ${sevs.high ?? 0} · Med ${sevs.medium ?? 0}`}
        />
        <KpiCard label="Jobs Queued" value={(jobs.queued ?? 0) + (jobs.dispatched ?? 0)} />
        <KpiCard label="Jobs Running" value={(jobs.running ?? 0) + (jobs.retrying ?? 0)} />
        <KpiCard label="Jobs Completed" value={jobs.completed ?? 0} />
        <KpiCard label="Jobs Failed" value={jobs.failed ?? 0} />
        <KpiCard
          label="Active Workers"
          value={data.workers_active}
          sublabel={data.workers_available ? "Heartbeat healthy" : "No active heartbeat"}
        />
        <KpiCard
          label="Outbox Pending / Failed"
          value={`${outbox.pending ?? 0} / ${outbox.failed ?? 0}`}
          sublabel={`Published: ${outbox.published ?? 0}`}
        />
      </div>

      <ActivityTimelineChart points={data.activity_timeline} />

      <div className="grid-2">
        <DistributionBarChart
          title="Violation Severity Distribution"
          items={[
            { label: "Critical", value: sevs.critical ?? 0, color: "#991b1b" },
            { label: "High", value: sevs.high ?? 0, color: "#c2410c" },
            { label: "Medium", value: sevs.medium ?? 0, color: "#ca8a04" },
            { label: "Low", value: sevs.low ?? 0, color: "#64748b" },
          ]}
        />
        <DistributionBarChart
          title="Evaluation Queue & Job Lifecycle"
          items={[
            { label: "Queued", value: jobs.queued ?? 0, color: "#64748b" },
            { label: "Dispatched", value: jobs.dispatched ?? 0, color: "#3b82f6" },
            { label: "Running", value: jobs.running ?? 0, color: "#1d4ed8" },
            { label: "Retrying", value: jobs.retrying ?? 0, color: "#d97706" },
            { label: "Completed", value: jobs.completed ?? 0, color: "#059669" },
            { label: "Failed", value: jobs.failed ?? 0, color: "#dc2626" },
          ]}
        />
      </div>

      <section className="card">
        <div className="card-header">
          <h2 className="card-title">Recent Violation Findings (Minimized Evidence Snippets)</h2>
          <Link to="/violations">View all findings</Link>
        </div>
        {data.recent_violations.length === 0 ? (
          <EmptyState
            title="No violations recorded yet"
            detail="Detected deterministic and semantic safety findings will appear here."
          />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Policy</th>
                  <th>Severity</th>
                  <th>Source</th>
                  <th>Call ID</th>
                  <th>Evidence Snippet</th>
                  <th>Timestamp</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_violations.map((v) => (
                  <tr key={v.id}>
                    <td>
                      <strong>{v.policy_name}</strong>{" "}
                      <span className="refresh-meta">v{v.policy_version}</span>
                    </td>
                    <td>
                      <SeverityBadge severity={v.severity} />
                    </td>
                    <td>
                      <SourceBadge source={v.source} />
                    </td>
                    <td className="mono">{shortUuid(v.call_id)}</td>
                    <td style={{ maxWidth: 340 }}>{v.evidence_snippet}</td>
                    <td className="mono">{formatUtcTimestamp(v.timestamp)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
