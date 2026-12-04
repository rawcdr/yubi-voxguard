import { useEffect } from "react";
import { Link } from "react-router-dom";
import { voxguardApi } from "../api/client";
import { DonutSeverityChart, HeroActivitySplineChart } from "../components/Charts";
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
  const queuedTotal = (jobs.queued ?? 0) + (jobs.dispatched ?? 0);
  const runningTotal = (jobs.running ?? 0) + (jobs.retrying ?? 0);

  const lifecycleItems = [
    { key: "Q", label: "Queued", count: jobs.queued ?? 0, tone: "neutral" },
    { key: "D", label: "Dispatched", count: jobs.dispatched ?? 0, tone: "info" },
    { key: "R", label: "Running", count: jobs.running ?? 0, tone: "info" },
    { key: "RT", label: "Retrying", count: jobs.retrying ?? 0, tone: "warn" },
    { key: "OK", label: "Completed", count: jobs.completed ?? 0, tone: "ok" },
    { key: "FL", label: "Failed", count: jobs.failed ?? 0, tone: "critical" },
  ];
  const lifecycleTotal = lifecycleItems.reduce((acc, item) => acc + item.count, 0);

  return (
    <>
      {error ? (
        <ErrorBanner message={`Background refresh warning: ${error}`} onRetry={() => void refresh()} />
      ) : null}

      <div className="overview-bento">
        {/* Left Main Bento Column */}
        <div className="overview-col-main">
          {/* Dark Forest Hero Card */}
          <section className="hero-dark-card">
            <div className="hero-top-row">
              <h2 className="hero-serif-title">Audit Volume &amp; Activity</h2>
              <span className="dark-pill-chip">Hourly UTC · Live</span>
            </div>

            <div className="hero-metric-row">
              <div>
                <span className="hero-kpi-label">Total Calls Ingested</span>
                <div className="hero-kpi-figure">{data.total_calls}</div>
              </div>

              <div className="hero-submetrics">
                <div className="hero-substat">
                  <span className="hero-substat-label">Total Evaluations</span>
                  <span className="hero-substat-val">{data.total_evaluations}</span>
                </div>
                <div className="hero-substat">
                  <span className="hero-substat-label">Total Violations</span>
                  <span className="hero-substat-val">{data.total_violations}</span>
                </div>
                <div className="hero-substat">
                  <span className="hero-substat-label">Severity Split</span>
                  <span className="hero-substat-val">
                    {`C ${sevs.critical ?? 0} · H ${sevs.high ?? 0} · M ${sevs.medium ?? 0}`}
                  </span>
                </div>
              </div>
            </div>

            <HeroActivitySplineChart points={data.activity_timeline} />

            <div className="hero-footer-row">
              <div className="hero-worker-stat">
                <span className="hero-kpi-label" style={{ marginBottom: 0 }}>
                  Active Workers
                </span>
                <div style={{ display: "flex", alignItems: "baseline", gap: 10 }}>
                  <span className="hero-worker-val">{data.workers_active}</span>
                  <span style={{ fontSize: 12, color: "#c8f169" }}>
                    {data.workers_available ? "Heartbeat healthy" : "No active heartbeat"}
                  </span>
                </div>
              </div>

              <div className="hero-cta-group">
                <button
                  type="button"
                  className="btn-lime"
                  onClick={() => void refresh()}
                  disabled={refreshing}
                >
                  + Refresh telemetry
                </button>
                <Link to="/jobs" className="btn-dark-outline">
                  Inspect Jobs →
                </Link>
              </div>
            </div>
          </section>

          {/* Bottom-Left Findings Table Card */}
          <section className="card">
            <div className="card-header">
              <h2 className="card-title">Recent Violation Findings</h2>
              <Link to="/violations">View all findings →</Link>
            </div>
            <p className="refresh-meta" style={{ margin: "-6px 0 12px" }}>
              Minimized Evidence Snippets (≤160 chars) · Full transcripts omitted
            </p>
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
                      <th>Policy &amp; Call</th>
                      <th>Source</th>
                      <th>Evidence Snippet</th>
                      <th style={{ textAlign: "right" }}>Severity</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.recent_violations.map((v) => (
                      <tr key={v.id}>
                        <td>
                          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                            <span className="circle-icon" aria-hidden="true">
                              {v.source === "llm" ? "S" : "D"}
                            </span>
                            <div style={{ minWidth: 0 }}>
                              <div style={{ fontWeight: 600, wordBreak: "break-word" }}>
                                {v.policy_name}{" "}
                                <span className="refresh-meta" style={{ fontWeight: 400 }}>
                                  v{v.policy_version}
                                </span>
                              </div>
                              <div className="refresh-meta mono">
                                {shortUuid(v.call_id)} · {formatUtcTimestamp(v.timestamp)}
                              </div>
                            </div>
                          </div>
                        </td>
                        <td>
                          <SourceBadge source={v.source} />
                        </td>
                        <td style={{ maxWidth: 230 }}>{v.evidence_snippet}</td>
                        <td style={{ textAlign: "right" }}>
                          <SeverityBadge severity={v.severity} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>

        {/* Right Bento Sidebar Stack */}
        <div className="overview-col-side">
          <DonutSeverityChart
            title="Violation Severity Distribution"
            items={[
              { label: "Critical", value: sevs.critical ?? 0, color: "#e05a52" },
              { label: "High", value: sevs.high ?? 0, color: "#e89a3c" },
              { label: "Medium", value: sevs.medium ?? 0, color: "#c8f169" },
              { label: "Low", value: sevs.low ?? 0, color: "#2d5a3c" },
            ]}
          />

          <section className="card">
            <div className="card-header">
              <h2 className="card-title">Evaluation Queue &amp; Job Lifecycle</h2>
              <span className="refresh-meta">Total: {lifecycleTotal}</span>
            </div>
            <div>
              {lifecycleItems.map((item) => (
                <div className="stack-row" key={item.label}>
                  <div className="stack-row-left">
                    <span className="date-chip">{item.key}</span>
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 13 }}>{item.label}</div>
                      <div className="refresh-meta">Async worker state</div>
                    </div>
                  </div>
                  <span className={`badge badge-${item.tone} mono`}>{item.count}</span>
                </div>
              ))}
            </div>
          </section>

          <section className="card">
            <div className="card-header">
              <h2 className="card-title">Runtime Telemetry</h2>
              <Link to="/infrastructure">Infra →</Link>
            </div>
            <div>
              <div className="stack-row">
                <div className="stack-row-left">
                  <span className="circle-icon" aria-hidden="true">JQ</span>
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 13 }}>Jobs Queued</div>
                    <div className="refresh-meta">Queued + Dispatched</div>
                  </div>
                </div>
                <span className="mono" style={{ fontWeight: 700 }}>{queuedTotal}</span>
              </div>

              <div className="stack-row">
                <div className="stack-row-left">
                  <span className="circle-icon" aria-hidden="true">JR</span>
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 13 }}>Jobs Running</div>
                    <div className="refresh-meta">Running + Retrying</div>
                  </div>
                </div>
                <span className="mono" style={{ fontWeight: 700 }}>{runningTotal}</span>
              </div>

              <div className="stack-row">
                <div className="stack-row-left">
                  <span className="circle-icon" aria-hidden="true">OB</span>
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 13 }}>Outbox Pending / Failed</div>
                    <div className="refresh-meta">{`Published: ${outbox.published ?? 0}`}</div>
                  </div>
                </div>
                <span className="mono" style={{ fontWeight: 700 }}>
                  {`${outbox.pending ?? 0} / ${outbox.failed ?? 0}`}
                </span>
              </div>

              <div className="stack-row">
                <div className="stack-row-left">
                  <span className="circle-icon" aria-hidden="true">DB</span>
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 13 }}>PostgreSQL &amp; Redis</div>
                    <div className="refresh-meta">Core persistence + broker</div>
                  </div>
                </div>
                <span className={`badge ${data.database_ok && data.redis_ok ? "badge-ok" : "badge-critical"}`}>
                  {data.database_ok && data.redis_ok ? "Healthy" : "Degraded"}
                </span>
              </div>
            </div>
          </section>
        </div>
      </div>
    </>
  );
}
