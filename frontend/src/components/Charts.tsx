import { Link } from "react-router-dom";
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

export function DonutSeverityChart({
  title,
  items,
}: {
  title: string;
  items: BarItem[];
}) {
  const total = items.reduce((acc, item) => acc + item.value, 0);
  const radius = 58;
  const circumference = 2 * Math.PI * radius;

  let cumulativeOffset = 0;
  const nonZero = items.filter((item) => item.value > 0);

  return (
    <section className="card">
      <div className="card-header">
        <h2 className="card-title">{title}</h2>
        <span className="refresh-meta">Total: {total}</span>
      </div>

      <div className="donut-wrap">
        <div className="donut-svg-container">
          <svg width="170" height="170" viewBox="0 0 170 170" role="img" aria-label={title}>
            <circle
              cx="85"
              cy="85"
              r={radius}
              fill="none"
              stroke="#eeeee8"
              strokeWidth="16"
            />
            {total > 0
              ? nonZero.map((item) => {
                  const pct = item.value / total;
                  const gap = nonZero.length > 1 ? 6 : 0;
                  const segLength = Math.max(4, pct * circumference - gap);
                  const strokeDasharray = `${segLength} ${circumference - segLength}`;
                  const strokeDashoffset = -cumulativeOffset;
                  cumulativeOffset += pct * circumference;
                  return (
                    <circle
                      key={item.label}
                      cx="85"
                      cy="85"
                      r={radius}
                      fill="none"
                      stroke={item.color}
                      strokeWidth="16"
                      strokeLinecap="round"
                      strokeDasharray={strokeDasharray}
                      strokeDashoffset={strokeDashoffset}
                      transform="rotate(-90 85 85)"
                    >
                      <title>{`${item.label}: ${item.value}`}</title>
                    </circle>
                  );
                })
              : null}
          </svg>
          <div className="donut-center">
            <span className="donut-center-value">{total}</span>
            <span className="donut-center-label">Findings</span>
          </div>
        </div>

        <div className="donut-legend">
          {items.map((item) => {
            const pct = total > 0 ? Math.round((item.value / total) * 100) : 0;
            return (
              <div className="legend-item" key={item.label}>
                <span className="legend-left">
                  <span className="legend-dot" style={{ backgroundColor: item.color }} />
                  {item.label}
                </span>
                <span className="mono" style={{ fontWeight: 600 }}>
                  {item.value} ({pct}%)
                </span>
              </div>
            );
          })}
        </div>

        <Link to="/violations" className="soft-pill-link">
          View all findings
        </Link>
      </div>
    </section>
  );
}

export function HeroActivitySplineChart({ points }: { points: DashboardActivityPoint[] }) {
  if (!points.length) {
    return (
      <div
        role="img"
        aria-label="Hourly calls, evaluations, and violations bar chart"
        style={{
          padding: "28px 16px",
          borderRadius: 16,
          border: "1px dashed rgba(255,255,255,0.16)",
          textAlign: "center",
          color: "var(--text-on-dark-muted)",
          fontSize: 13,
        }}
      >
        No evaluation activity recorded yet. Submit a call to populate hourly telemetry.
      </div>
    );
  }

  // Pad baseline anchor when there is only 1 active hour so the lime area curve renders crisply
  const plotted: DashboardActivityPoint[] =
    points.length === 1
      ? [
          { bucket: "Start", calls: 0, evaluations: 0, violations: 0 },
          points[0],
        ]
      : points;

  const width = 780;
  const height = 200;
  const padL = 36;
  const padR = 24;
  const padT = 22;
  const padB = 34;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;
  const rawMax = Math.max(
    1,
    ...plotted.flatMap((pt) => [pt.calls, pt.evaluations, pt.violations]),
  );
  const maxVal = rawMax <= 2 ? rawMax + 1 : Math.ceil(rawMax * 1.15);

  const coord = (idx: number, val: number): [number, number] => {
    const x = padL + (plotted.length > 1 ? (idx / (plotted.length - 1)) * innerW : innerW / 2);
    const y = padT + innerH - (val / maxVal) * innerH;
    return [Number(x.toFixed(1)), Number(y.toFixed(1))];
  };

  const callCoords = plotted.map((pt, i) => coord(i, pt.calls));
  const linePath = callCoords
    .map(([x, y], i) => `${i === 0 ? "M" : "L"} ${x} ${y}`)
    .join(" ");
  const firstX = callCoords[0][0];
  const lastX = callCoords[callCoords.length - 1][0];
  const lastY = callCoords[callCoords.length - 1][1];
  const areaPath = `${linePath} L ${lastX} ${padT + innerH} L ${firstX} ${padT + innerH} Z`;
  const latestPt = points[points.length - 1];

  return (
    <div className="hero-chart-box">
      <svg
        width="100%"
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="Hourly calls, evaluations, and violations bar chart"
      >
        <defs>
          <linearGradient id="voxLimeArea" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#c8f169" stopOpacity="0.28" />
            <stop offset="100%" stopColor="#c8f169" stopOpacity="0.0" />
          </linearGradient>
        </defs>

        {[0, 0.5, 1].map((frac) => {
          const y = padT + innerH - frac * innerH;
          const labelVal = Math.round(frac * maxVal);
          return (
            <g key={frac}>
              <line
                x1={padL}
                y1={y}
                x2={width - padR}
                y2={y}
                stroke="rgba(255,255,255,0.08)"
                strokeDasharray="3 4"
              />
              <text x={padL - 8} y={y + 4} textAnchor="end" fontSize="10.5" fill="#8b9484">
                {labelVal}
              </text>
            </g>
          );
        })}

        {/* Vertical dashed guide at latest bucket */}
        <line
          x1={lastX}
          y1={padT}
          x2={lastX}
          y2={padT + innerH}
          stroke="rgba(200, 241, 105, 0.25)"
          strokeDasharray="3 4"
        />

        {/* Lime gradient curve matching hero dark reference */}
        <path d={areaPath} fill="url(#voxLimeArea)" />
        <path
          d={linePath}
          fill="none"
          stroke="#c8f169"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />

        {/* Compact grouped bar accents per bucket for exact call/eval/violation counts */}
        {plotted.map((pt, idx) => {
          const [cx] = coord(idx, 0);
          const evalH = Math.round((pt.evaluations / maxVal) * (innerH * 0.65));
          const violH = Math.round((pt.violations / maxVal) * (innerH * 0.65));
          return (
            <g key={`${pt.bucket}-${idx}`}>
              {pt.bucket !== "Start" ? (
                <>
                  <rect
                    x={cx - 7}
                    y={padT + innerH - evalH}
                    width="5"
                    height={Math.max(2, evalH)}
                    rx="2"
                    fill="rgba(255,255,255,0.28)"
                  >
                    <title>{`${pt.bucket}: ${pt.evaluations} evaluations`}</title>
                  </rect>
                  <rect
                    x={cx + 1}
                    y={padT + innerH - violH}
                    width="5"
                    height={Math.max(2, violH)}
                    rx="2"
                    fill="rgba(248, 113, 113, 0.72)"
                  >
                    <title>{`${pt.bucket}: ${pt.violations} violations`}</title>
                  </rect>
                </>
              ) : null}
              <text
                x={cx}
                y={padT + innerH + 18}
                textAnchor="middle"
                fontSize="10.5"
                fill="#8b9484"
              >
                {pt.bucket === "Start" ? "Baseline" : pt.bucket.slice(11)}
              </text>
            </g>
          );
        })}

        {/* Active end dot & floating lime pill callout */}
        <circle cx={lastX} cy={lastY} r="7" fill="rgba(200,241,105,0.28)" />
        <circle cx={lastX} cy={lastY} r="4" fill="#c8f169" />

        <g transform={`translate(${Math.max(padL, lastX - 165)}, ${Math.max(4, lastY - 14)})`}>
          <rect width="148" height="24" rx="12" fill="#c8f169" />
          <text
            x="74"
            y="16"
            textAnchor="middle"
            fontSize="11"
            fontWeight="700"
            fill="#161b14"
          >
            {`${latestPt.calls} calls · ${latestPt.violations} viol`}
          </text>
        </g>
      </svg>
    </div>
  );
}

export function ActivityTimelineChart({ points }: { points: DashboardActivityPoint[] }) {
  return (
    <section className="hero-dark-card">
      <div className="hero-top-row">
        <h2 className="hero-serif-title" style={{ fontSize: 24 }}>
          Evaluation Activity Timeline (Hourly UTC)
        </h2>
        <span className="dark-pill-chip">Calls · Evaluations · Violations</span>
      </div>
      <HeroActivitySplineChart points={points} />
    </section>
  );
}
