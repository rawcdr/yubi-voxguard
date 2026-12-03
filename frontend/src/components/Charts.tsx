import type { DashboardActivityPoint } from "../types/api";
import { EmptyState } from "./States";

export interface BarItem {
  label: string;
  value: number;
  color: string;
}

export function DistributionBarChart({
  title,
  items,
}: {
  title: string;
  items: BarItem[];
}) {
  const maxVal = Math.max(1, ...items.map((item) => item.value));
  const total = items.reduce((acc, item) => acc + item.value, 0);

  return (
    <section className="card">
      <div className="card-header">
        <h2 className="card-title">{title}</h2>
        <span className="refresh-meta">Total: {total}</span>
      </div>
      {total === 0 ? (
        <EmptyState title="No recorded counts yet" detail="Counts update automatically from backend activity." />
      ) : (
        <div aria-label={title}>
          {items.map((item) => (
            <div className="bar-row" key={item.label}>
              <span style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>{item.label}</span>
              <div className="bar-track" aria-hidden="true">
                <div
                  className="bar-fill"
                  style={{
                    width: `${Math.round((item.value / maxVal) * 100)}%`,
                    backgroundColor: item.color,
                  }}
                />
              </div>
              <span className="mono" style={{ textAlign: "right" }}>
                {item.value}
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

export function ActivityTimelineChart({ points }: { points: DashboardActivityPoint[] }) {
  if (!points.length) {
    return (
      <section className="card">
        <div className="card-header">
          <h2 className="card-title">Evaluation Activity Timeline (UTC)</h2>
        </div>
        <EmptyState
          title="No evaluation activity recorded yet"
          detail="Ingest a call or run an evaluation job to populate hourly metrics."
        />
      </section>
    );
  }

  const maxCount = Math.max(
    1,
    ...points.flatMap((pt) => [pt.calls, pt.evaluations, pt.violations]),
  );
  const barGroupWidth = 52;
  const chartWidth = Math.max(420, points.length * barGroupWidth + 40);
  const chartHeight = 160;
  const baselineY = 132;

  return (
    <section className="card">
      <div className="card-header">
        <h2 className="card-title">Evaluation Activity Timeline (Hourly UTC)</h2>
        <div style={{ display: "flex", gap: 12, fontSize: 12 }}>
          <span>
            <span style={{ color: "#1d4ed8", fontWeight: 700 }}>■</span> Calls
          </span>
          <span>
            <span style={{ color: "#059669", fontWeight: 700 }}>■</span> Evaluations
          </span>
          <span>
            <span style={{ color: "#dc2626", fontWeight: 700 }}>■</span> Violations
          </span>
        </div>
      </div>
      <div className="table-wrap">
        <svg
          width="100%"
          height={chartHeight}
          viewBox={`0 0 ${chartWidth} ${chartHeight}`}
          role="img"
          aria-label="Hourly calls, evaluations, and violations bar chart"
        >
          <line x1="16" y1={baselineY} x2={chartWidth - 16} y2={baselineY} stroke="#cbd5e1" />
          {points.map((pt, idx) => {
            const x0 = 24 + idx * barGroupWidth;
            const scale = 110 / maxCount;
            const callH = Math.round(pt.calls * scale);
            const evalH = Math.round(pt.evaluations * scale);
            const violH = Math.round(pt.violations * scale);
            return (
              <g key={pt.bucket}>
                <rect x={x0} y={baselineY - callH} width="10" height={callH} fill="#1d4ed8" rx="2">
                  <title>{`${pt.bucket}: ${pt.calls} calls`}</title>
                </rect>
                <rect x={x0 + 12} y={baselineY - evalH} width="10" height={evalH} fill="#059669" rx="2">
                  <title>{`${pt.bucket}: ${pt.evaluations} evaluations`}</title>
                </rect>
                <rect x={x0 + 24} y={baselineY - violH} width="10" height={violH} fill="#dc2626" rx="2">
                  <title>{`${pt.bucket}: ${pt.violations} violations`}</title>
                </rect>
                <text
                  x={x0 + 17}
                  y={baselineY + 15}
                  textAnchor="middle"
                  fontSize="10"
                  fill="#64748b"
                >
                  {pt.bucket.slice(11)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </section>
  );
}
