import { useEffect } from "react";
import { voxguardApi } from "../api/client";
import { KpiCard } from "../components/KpiCard";
import { EmptyState, ErrorBanner, formatUtcTimestamp, LoadingState } from "../components/States";
import { usePolling } from "../hooks/usePolling";
import type { PageSyncProps } from "./OverviewPage";

export function WorkersInfraPage({ pollingMs, refreshSignal, onSyncMeta }: PageSyncProps) {
  const { data, loading, refreshing, error, lastRefreshedAt, refresh } = usePolling(
    async (signal) => {
      const [live, ready, ops] = await Promise.all([
        voxguardApi.getHealthLive(signal),
        voxguardApi.getHealthReady(signal),
        voxguardApi.getOpsStatus(signal),
      ]);
      return { live, ready, ops };
    },
    pollingMs,
    [refreshSignal],
  );

  useEffect(() => {
    onSyncMeta(lastRefreshedAt, refreshing);
  }, [lastRefreshedAt, refreshing, onSyncMeta]);

  if (loading && !data) {
    return <LoadingState message="Inspecting infrastructure health and worker heartbeats..." />;
  }
  if (error && !data) {
    return <ErrorBanner message={error} onRetry={() => void refresh()} />;
  }
  if (!data) {
    return <EmptyState title="Infrastructure telemetry unavailable" />;
  }

  const { live, ready, ops } = data;
  const retries = Number(ops.runtime_counters.evaluation_job_retries_total ?? 0);

  return (
    <>
      {ready.status === "ready" && !ready.workers_available ? (
        <div className="alert-banner alert-warn" role="alert">
          <span>
            <strong>API Ready, Workers Unavailable:</strong> API process and backing stores are
            reachable, but zero active Celery worker heartbeats are present in Redis. Async jobs
            will remain queued until workers connect.
          </span>
        </div>
      ) : null}

      <div className="kpi-grid">
        <KpiCard
          label="API Liveness"
          value={live.status === "alive" ? "Alive" : live.status}
          sublabel={`v${live.version} (${live.environment})`}
        />
        <KpiCard
          label="API Readiness"
          value={ready.status === "ready" ? "Ready" : "Degraded"}
          sublabel="DB + Redis dependency probe"
        />
        <KpiCard
          label="PostgreSQL / DB"
          value={ops.database_ok ? "Connected" : "Down"}
          sublabel={ready.details.database ?? ""}
        />
        <KpiCard
          label="Redis Broker"
          value={ops.redis_ok ? "Connected" : "Down"}
          sublabel={ready.details.redis ?? ""}
        />
        <KpiCard
          label="Worker Availability"
          value={ready.workers_available ? "Available" : "Unavailable"}
          sublabel={`Active heartbeats: ${ops.workers_active}`}
        />
        <KpiCard
          label="Scheduled Job Retries"
          value={retries}
          sublabel="In-process API/worker counter"
        />
      </div>

      <section className="card">
        <div className="card-header">
          <h2 className="card-title">Active Celery Worker Heartbeats ({ops.workers.length})</h2>
        </div>
        {ops.workers.length === 0 ? (
          <EmptyState
            title="No active worker heartbeats detected"
            detail="Start a Celery worker process to register heartbeats in Redis."
          />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Worker ID</th>
                  <th>PID</th>
                  <th>Queue</th>
                  <th>Concurrency</th>
                  <th>Last Heartbeat (UTC)</th>
                </tr>
              </thead>
              <tbody>
                {ops.workers.map((w) => (
                  <tr key={w.worker_id}>
                    <td className="mono">{w.worker_id}</td>
                    <td className="mono">{w.pid}</td>
                    <td className="mono">{w.queue ?? "—"}</td>
                    <td className="mono">{w.concurrency ?? "—"}</td>
                    <td className="mono">{formatUtcTimestamp(w.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="grid-2">
        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Queue &amp; Outbox Counts</h2>
          </div>
          <table>
            <tbody>
              {Object.entries(ops.evaluation_jobs_by_status).map(([st, cnt]) => (
                <tr key={`job-${st}`}>
                  <th>Job: {st}</th>
                  <td className="mono">{cnt}</td>
                </tr>
              ))}
              {Object.entries(ops.outbox_events_by_status).map(([st, cnt]) => (
                <tr key={`outbox-${st}`}>
                  <th>Outbox: {st}</th>
                  <td className="mono">{cnt}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Semantic Provider Failures by Category</h2>
          </div>
          {Object.keys(ops.semantic_failures_by_category).length === 0 ? (
            <EmptyState title="No semantic provider failures recorded" />
          ) : (
            <table>
              <tbody>
                {Object.entries(ops.semantic_failures_by_category).map(([cat, cnt]) => (
                  <tr key={cat}>
                    <th className="mono">{cat}</th>
                    <td className="mono">{cnt}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
    </>
  );
}
