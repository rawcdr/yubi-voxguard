import { useEffect, useState } from "react";
import { voxguardApi } from "../api/client";
import { EmptyState, ErrorBanner, formatUtcTimestamp, LoadingState, shortUuid } from "../components/States";
import { SeverityBadge, SourceBadge } from "../components/StatusBadge";
import { usePolling } from "../hooks/usePolling";
import type { PolicyResponse } from "../types/api";
import type { PageSyncProps } from "./OverviewPage";

const PAGE_SIZE = 20;

export function ViolationsPage({ pollingMs, refreshSignal, onSyncMeta }: PageSyncProps) {
  const [severity, setSeverity] = useState("");
  const [policyId, setPolicyId] = useState("");
  const [source, setSource] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [offset, setOffset] = useState(0);
  const [policies, setPolicies] = useState<PolicyResponse[]>([]);

  useEffect(() => {
    const controller = new AbortController();
    voxguardApi
      .getPolicies({ limit: 50 }, controller.signal)
      .then((res) => setPolicies(res.items))
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  const isoFrom = dateFrom ? new Date(dateFrom).toISOString() : undefined;
  const isoTo = dateTo ? new Date(dateTo).toISOString() : undefined;

  const { data, loading, refreshing, error, lastRefreshedAt, refresh } = usePolling(
    (signal) =>
      voxguardApi.getViolations(
        {
          severity: severity || undefined,
          policy_id: policyId || undefined,
          source: source || undefined,
          date_from: isoFrom,
          date_to: isoTo,
          limit: PAGE_SIZE,
          offset,
        },
        signal,
      ),
    pollingMs,
    [severity, policyId, source, isoFrom, isoTo, offset, refreshSignal],
  );

  useEffect(() => {
    onSyncMeta(lastRefreshedAt, refreshing);
  }, [lastRefreshedAt, refreshing, onSyncMeta]);

  return (
    <>
      <div className="alert-banner alert-info">
        <span>
          <strong>Data Minimization Active:</strong> Only matched evidence snippets (&le;160 chars)
          and concise reasoning summaries are surfaced here. Full conversation transcripts are not
          displayed.
        </span>
      </div>

      <section className="card">
        <div className="filters-bar">
          <div className="field">
            <label htmlFor="viol-severity-filter">Severity</label>
            <select
              id="viol-severity-filter"
              value={severity}
              onChange={(e) => {
                setOffset(0);
                setSeverity(e.target.value);
              }}
            >
              <option value="">All severities</option>
              <option value="critical">critical</option>
              <option value="high">high</option>
              <option value="medium">medium</option>
              <option value="low">low</option>
            </select>
          </div>

          <div className="field">
            <label htmlFor="viol-policy-filter">Policy</label>
            <select
              id="viol-policy-filter"
              value={policyId}
              onChange={(e) => {
                setOffset(0);
                setPolicyId(e.target.value);
              }}
            >
              <option value="">All policies</option>
              {policies.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} (v{p.version})
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label htmlFor="viol-source-filter">Finding Source</label>
            <select
              id="viol-source-filter"
              value={source}
              onChange={(e) => {
                setOffset(0);
                setSource(e.target.value);
              }}
            >
              <option value="">All sources</option>
              <option value="deterministic">Deterministic rule</option>
              <option value="llm">Semantic (LLM)</option>
            </select>
          </div>

          <div className="field">
            <label htmlFor="viol-date-from">From</label>
            <input
              id="viol-date-from"
              type="datetime-local"
              value={dateFrom}
              onChange={(e) => {
                setOffset(0);
                setDateFrom(e.target.value);
              }}
            />
          </div>

          <div className="field">
            <label htmlFor="viol-date-to">To</label>
            <input
              id="viol-date-to"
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
              setSeverity("");
              setPolicyId("");
              setSource("");
              setDateFrom("");
              setDateTo("");
              setOffset(0);
            }}
          >
            Reset
          </button>
        </div>
      </section>

      {loading && !data ? <LoadingState message="Loading policy violations..." /> : null}
      {error && !data ? <ErrorBanner message={error} onRetry={() => void refresh()} /> : null}

      {data ? (
        <section className="card">
          <div className="card-header">
            <h2 className="card-title">Audit Findings ({data.total})</h2>
          </div>
          {data.items.length === 0 ? (
            <EmptyState
              title="No policy violations match these filters"
              detail="Adjust filters or evaluate additional calls."
            />
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Violation ID</th>
                    <th>Policy</th>
                    <th>Severity</th>
                    <th>Source</th>
                    <th>Call / Turn</th>
                    <th>Evidence Snippet</th>
                    <th>Reasoning Summary</th>
                    <th>Timestamp</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((v) => (
                    <tr key={v.id}>
                      <td className="mono">{shortUuid(v.id)}</td>
                      <td>
                        <div>
                          <strong>{v.policy_name}</strong>
                        </div>
                        <span className="refresh-meta">
                          v{v.policy_version} · {v.rule_id}
                        </span>
                      </td>
                      <td>
                        <SeverityBadge severity={v.severity} />
                      </td>
                      <td>
                        <SourceBadge source={v.source} />
                      </td>
                      <td className="mono">
                        <div>Call: {shortUuid(v.call_id)}</div>
                        <div className="refresh-meta">Turn: {shortUuid(v.turn_id)}</div>
                      </td>
                      <td style={{ maxWidth: 260 }}>{v.evidence_snippet}</td>
                      <td style={{ maxWidth: 240, color: "var(--text-secondary)" }}>
                        {v.reasoning_summary ?? "Deterministic rule match"}
                      </td>
                      <td className="mono">{formatUtcTimestamp(v.timestamp)}</td>
                    </tr>
                  ))}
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
    </>
  );
}
