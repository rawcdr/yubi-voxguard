export function SeverityBadge({ severity }: { severity: string }) {
  const cls =
    severity === "critical"
      ? "badge-critical"
      : severity === "high"
        ? "badge-high"
        : severity === "medium"
          ? "badge-medium"
          : "badge-low";
  return <span className={`badge ${cls}`}>{severity.toUpperCase()}</span>;
}

export function JobStatusBadge({ status }: { status: string }) {
  const cls =
    status === "completed"
      ? "badge-ok"
      : status === "failed" || status === "cancelled"
        ? "badge-critical"
        : status === "retrying"
          ? "badge-warn"
          : status === "running"
            ? "badge-info"
            : "badge-neutral";
  return <span className={`badge ${cls}`}>{status}</span>;
}

export function SourceBadge({ source }: { source: "deterministic" | "llm" }) {
  return source === "llm" ? (
    <span className="badge badge-info">Semantic (LLM)</span>
  ) : (
    <span className="badge badge-neutral">Deterministic</span>
  );
}
