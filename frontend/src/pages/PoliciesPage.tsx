import { useEffect, useState } from "react";
import { voxguardApi } from "../api/client";
import { EmptyState, ErrorBanner, formatUtcTimestamp, LoadingState } from "../components/States";
import { SeverityBadge } from "../components/StatusBadge";
import { usePolling } from "../hooks/usePolling";
import type { PolicyResponse } from "../types/api";
import type { PageSyncProps } from "./OverviewPage";

export function PoliciesPage({ pollingMs, refreshSignal, onSyncMeta }: PageSyncProps) {
  const [selected, setSelected] = useState<PolicyResponse | null>(null);
  const { data, loading, refreshing, error, lastRefreshedAt, refresh } = usePolling(
    (signal) => voxguardApi.getPolicies({ limit: 100, offset: 0 }, signal),
    pollingMs,
    [refreshSignal],
  );

  useEffect(() => {
    onSyncMeta(lastRefreshedAt, refreshing);
  }, [lastRefreshedAt, refreshing, onSyncMeta]);

  if (loading && !data) {
    return <LoadingState message="Loading configured policy registry..." />;
  }
  if (error && !data) {
    return <ErrorBanner message={error} onRetry={() => void refresh()} />;
  }
  if (!data || data.items.length === 0) {
    return <EmptyState title="No policies registered" />;
  }

  return (
    <>
      <div className="alert-banner alert-info">
        <span>
          <strong>Read-Only Demonstration Policy Registry:</strong> Policies displayed below are
          versioned demonstration rulesets seeded in VoxGuard. Editing is intentionally disabled to
          preserve audit history immutability.
        </span>
      </div>

      <section className="card">
        <div className="card-header">
          <h2 className="card-title">Configured Safety Policies ({data.total})</h2>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Policy Name</th>
                <th>Category</th>
                <th>Severity</th>
                <th>Version</th>
                <th>State</th>
                <th>Rule Count</th>
                <th>Inspect</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((p) => (
                <tr key={p.id}>
                  <td>
                    <strong>{p.name}</strong>
                    <div className="refresh-meta">{p.description}</div>
                  </td>
                  <td className="mono">{p.category}</td>
                  <td>
                    <SeverityBadge severity={p.severity} />
                  </td>
                  <td className="mono">v{p.version}</td>
                  <td>
                    <span className={`badge ${p.enabled ? "badge-ok" : "badge-neutral"}`}>
                      {p.enabled ? "Enabled" : "Disabled"}
                    </span>
                  </td>
                  <td className="mono">{p.rules.length}</td>
                  <td>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => setSelected((cur) => (cur?.id === p.id ? null : p))}
                    >
                      {selected?.id === p.id ? "Close" : "Inspect"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {selected ? (
        <section className="card">
          <div className="card-header">
            <h2 className="card-title">
              Policy Rule Breakdown: {selected.name} (v{selected.version})
            </h2>
            <span className="refresh-meta">Updated {formatUtcTimestamp(selected.updated_at)}</span>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Rule ID</th>
                  <th>Type</th>
                  <th>Scope</th>
                  <th>Enabled</th>
                  <th>Description</th>
                </tr>
              </thead>
              <tbody>
                {selected.rules.map((r) => (
                  <tr key={r.rule_id}>
                    <td className="mono">{r.rule_id}</td>
                    <td className="mono">{r.rule_type}</td>
                    <td className="mono">{r.scope}</td>
                    <td>{r.enabled ? "Yes" : "No"}</td>
                    <td>{r.description}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </>
  );
}
